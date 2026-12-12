"""Read native work SSBOs and RGBA16F reconstructions. Accepts live or verified archived captures."""
import argparse
import collections
import gzip
import hashlib
import json
import math
import statistics
import struct
from pathlib import Path

HERE=Path(__file__).resolve().parent
SPEC=json.loads((HERE/'points.json').read_text())
STATUS={1:'surface',2:'background',3:'unavailable',4:'unscheduled'}
POINTS=[(name,c[0]+d[0],c[1]+d[1]) for name,c in SPEC['roi_centers'].items() for d in SPEC['offsets']]
def check(test,message):
    if not test: raise ValueError(message)
def sha(data):return hashlib.sha256(data).hexdigest()
def mean4(a,b):return [(x+y)/2 for x,y in zip(a,b)]
def lerp(a,b,t):return [x+(y-x)*t for x,y in zip(a,b)]
def luma(v):return sum(a*b for a,b in zip(v,[.2126,.7152,.0722]))

def read(run,folder,meta,stage,name):
    matches=[r for r in meta['resources'] if r['pass']==stage and r['name']==name]
    check(len(matches)==1 and matches[0]['status']=='captured',f'missing or ambiguous {stage}/{name} in {folder}')
    r=matches[0];p=folder/r['file']
    if p.exists():data=p.read_bytes()
    else:
        archive=json.loads((run/'raw-manifest.json').read_text())
        rec=next(v for v in archive['files'] if v['path']==str(p.relative_to(run)))
        data=gzip.decompress((run/rec['object']).read_bytes());check(sha(data)==rec['sha256'],str(p)+' archive checksum')
    check(len(data)==r['bytes'],str(p)+' capture length')
    return data,r

def sample(data,w,h,x,y,full=(1920,1080)):
    u=(x+.5)*w/full[0]-.5; v=(y+.5)*h/full[1]-.5
    left=math.floor(u);top=math.floor(v)
    def tex(dx,dy):
        i=max(0,min(w-1,left+dx));j=max(0,min(h-1,top+dy))
        return struct.unpack_from('<4e',data,(j*w+i)*8)
    return lerp(lerp(tex(0,0),tex(1,0),u-left),lerp(tex(0,1),tex(1,1),u-left),v-top)

def summarize(rows):
    surface=[r for r in rows if r['status']=='surface']
    out={'points':len(rows),'states':dict(collections.Counter(r['status'] for r in rows)),'valid_surface_points':len(surface)}
    if surface:
        expected=[luma(r['native_E']) for r in surface];observed=[luma(r['product_E']) for r in surface]
        errors=[p-e for p,e in zip(observed,expected)];rgb=[x for r in surface for x in r['product_minus_native_E']]
        out.update(mean_native_E_luma=statistics.mean(expected),mean_product_E_luma=statistics.mean(observed),
            mean_signed_luma_error=statistics.mean(errors),mean_abs_luma_error=statistics.mean(map(abs,errors)),
            max_abs_luma_error=max(map(abs,errors)),linear_RGB_RMSE=math.sqrt(statistics.mean(x*x for x in rgb)),
            relative_L1_luma=sum(map(abs,errors))/sum(expected) if sum(expected)>0 else None,
            mean_split_halfspread_luma=statistics.mean(r['split_halfspread_luma'] for r in surface),
            mean_native_coverage=statistics.mean(r['native_coverage'] for r in surface),
            mean_product_coverage=statistics.mean(r['product_coverage'] for r in surface),
            full_bvh_directional_unknowns=sum(r['directional_unknowns'] for r in surface))
    return out

def frame_rows(work,tex,tm,ordinal,engine_frame):
    check(len(work)>=20*25*4 and len(work)%4==0,'truncated work SSBO')
    check(tm['width']==480 and tm['height']==270 and tm['bpp']==8 and tm['format']==55
          and tm['depth']==1 and tm['source_x']==0 and tm['source_y']==0,'need uncropped native RGBA16F 480x270 reconstruction')
    rows=[]
    for i,(name,x,y) in enumerate(POINTS):
        off=i*100
        tag,packed,depthbits,rgb,context=struct.unpack_from('<5I',work,off)
        status=tag&255;phase=context&255;shader_ordinal=context>>9
        check(tag==(0xE1C00000|i<<8|status) and status in STATUS and packed==(x|y<<16),f'point {i} receipt/coordinates')
        check(shader_ordinal in (0,ordinal) and (shader_ordinal>0 or (phase in (0,1+engine_frame%16))),f'point {i} mismatched frame')
        check(status!=4,f'point {i} did not execute; frame {ordinal} phase {phase}')
        depth=struct.unpack('<f',struct.pack('<I',depthbits))[0]
        check(rgb>>24==0,'invalid normal encoding')
        normal=[(rgb>>(8*j))&255 for j in range(3)]
        if status==1:check(math.isfinite(depth) and 0<=depth<1,f'point {i} invalid foreground depth')
        if status==2:check(depth>=1,f'point {i} invalid background depth')
        partials=[];unknown=0
        for part in range(4):
            *v,receipt=struct.unpack_from('<4fI',work,off+20+20*part)
            check(receipt&0xffff0000==(0xA7000000|i<<18|part<<16),f'point {i} part {part} receipt')
            check(all(math.isfinite(f) and f>=0 for f in v) and 0<=v[3]<=1,f'nonfinite or invalid partial {i}:{part}')
            if status!=1:check(v==[0.,0.,0.,0.] and (receipt&65535)==0,'invalid sample fabricated')
            unknown+=receipt&65535;partials.append(v)
        a=mean4(*partials[:2]);b=mean4(*partials[2:]);combined=mean4(a,b)
        product=sample(tex,tm['width'],tm['height'],x,y)
        check(all(math.isfinite(v) for v in product),'nonfinite product reconstruction')
        row={'roi':name,'point':i,'pixel':[x,y],'status':STATUS[status],'depth':depth if math.isfinite(depth) else None,
             'depth_bits':f'{depthbits:08x}','gbuffer_normal_RGB8':normal,'shader_ordinal':shader_ordinal,'phase':phase,
             'product_E':product[:3],'product_coverage':product[3],
             'hemisphere_paths':8192 if status==1 else 0,'directional_unknowns':unknown}
        if status in (1,2):
            row.update(native_E=combined[:3],native_coverage=combined[3],replicate_RGBA=[a,b],
                product_minus_native_E=[p-e for p,e in zip(product,combined)][:3],
                split_halfspread_RGB=[abs(p-e)/2 for p,e in zip(a,b)][:3],split_halfspread_luma=abs(luma(a)-luma(b))/2)
        rows.append(row)
    return rows

def analyze(run,reference_summary=None):
    metadata=json.loads((run/'run.json').read_text());env=metadata['environment']
    job_file=run/'oracle-job.json'
    manifest=(json.loads(job_file.read_text())['instrumented_manifest'] if job_file.exists() else
              json.loads((Path(env['PRIMAL_SHADER_ROOT'])/'oracle-manifest.json').read_text()))
    check(manifest['spec_sha256']==sha((HERE/'points.json').read_bytes()),'sample specification version mismatch')
    output={'spec':SPEC,'manifest':manifest,'binary_sha256':metadata['binary_sha256'],'model_sha256':metadata['model_sha256'],
            'camera_script':env.get('SPONZA_CAM_SCRIPT'),'product_samples':env.get('PRIMAL_VK_WORLD_BOUNCE_SAMPLES'),
            'texture_producer':'WorldBounceReconstruct/WorldBounceReconstructed','frames':[]}
    if 'p1' in metadata:
        output['p1']=metadata['p1']
        output['camera_override']=env.get('SPGI_CAM')
    allrows=[]
    for ordinal in metadata['frames']:
        folder=run/('frame-'+str(ordinal));meta=json.loads((folder/'capture.json').read_text())
        check(meta['ordinal']==ordinal and meta['completion_checked'] and meta['complete'],'invalid frame '+str(ordinal))
        data,wm=read(run,folder,meta,'WorldBounce.Work','receivers');texture,tm=read(run,folder,meta,'WorldBounceReconstruct','WorldBounceReconstructed')
        check(wm['source_offset']==0,'wrong work prefix')
        rows=frame_rows(data,texture,tm,ordinal,meta['engine_frame']);allrows.extend(rows)
        output['frames'].append({'ordinal':ordinal,'engine_frame':meta['engine_frame'],'work_sha256':sha(data),
            'texture_sha256':sha(texture),'summary':summarize(rows),'by_roi':{r:summarize([v for v in rows if v['roi']==r]) for r in SPEC['roi_centers']},'pixels':rows})
    output['all_surfaces']=summarize(allrows)
    output['all_by_roi']={name:summarize([r for r in allrows if r['roi']==name]) for name in SPEC['roi_centers']}
    if reference_summary:
        baseline=json.loads(reference_summary.read_text())
        if 'p1' in output and 'p1' in baseline:
            check(all(baseline['p1'][k]==output['p1'][k] for k in ('sha','inputs_sha256','scene')) and
                  baseline['camera_script']==output['camera_script'] and
                  baseline.get('camera_override')==output.get('camera_override') and
                  [f['ordinal'] for f in baseline['frames']]==metadata['frames'],'different P1 inputs or trajectory')
        check(baseline['manifest']['frozen_measurement_functions_sha256']==manifest['frozen_measurement_functions_sha256'] and
              baseline['manifest']['dispatch_shader_sha256']==manifest['dispatch_shader_sha256'] and
              baseline['manifest']['spec_sha256']==manifest['spec_sha256'],'different oracle inputs')
        old_by_frame={f['ordinal']:f for f in baseline['frames']};pair=[]
        for f in output['frames']:
            old=old_by_frame[f['ordinal']]
            for r,a in zip(f['pixels'], old['pixels'],strict=True):
                check(r['point']==a['point'] and r['pixel']==a['pixel'],'different receiver specifications')
                same=all(r[k]==a[k] for k in ('status','depth_bits','gbuffer_normal_RGB8'))
                valid=same and r['status']=='surface'
                pair.append({'ordinal':f['ordinal'],'roi':r['roi'],'point':r['point'],'same_gbuffer':same,
                    'native_reference_identical':all(r.get(k)==a.get(k) for k in ('replicate_RGBA','directional_unknowns')),
                    'max_abs_native_E_delta':max(abs(x-y) for x,y in zip(r['native_E'],a['native_E'])) if valid else None,
                    'abs_luma_error_delta_vs_other':(abs(luma(r['product_minus_native_E']))-abs(luma(a['product_minus_native_E']))) if valid else None})
        output['paired']={'reference':str(reference_summary),'num_points':len(pair),'same_gbuffer':sum(r['same_gbuffer'] for r in pair),
            'native_reference_identical':sum(r['native_reference_identical'] for r in pair),'points':pair}
    return output

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('capture',type=Path);p.add_argument('output',type=Path)
    p.add_argument('--compare',type=Path,help='summary.json from the other run, checked for identical receiver inputs')
    a=p.parse_args();out=analyze(a.capture,a.compare);a.output.write_text(json.dumps(out,indent=2,allow_nan=False)+'\n')
    print(json.dumps(out['all_surfaces'],indent=2))
