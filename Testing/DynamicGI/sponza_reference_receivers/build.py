"""Compile a diagnostic-only WorldBounce overlay, with the same frozen reference functions for any product root."""
import argparse
import collections
import os
import posixpath
import shutil
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
REL = Path('Engine/Graphics/Vulkan/shaders/Lumen')
SOURCE = REL / 'WorldBounceReference.comp'
REPO = HERE.parents[2]
REFERENCE = '50eb2787f6e18b72b7f4d501a7c27e0c828b663a'
REFERENCE_SHA256 = 'd16f3b59dacffd7252443b01b50511c930fe1eab3a4f35f8e7865ad273e385a0'
def sha(data): return hashlib.sha256(data).hexdigest()

def one(text, a, b):
    if text.count(a) != 1: raise ValueError(f'expected one match for {a!r}')
    return text.replace(a,b)

def flatten(read):
    # Match build_spv.sh, which expands include paths relative to the Lumen entry point.
    def expand(path):
        lines=[]
        for line in read(path).splitlines():
            inc=re.match(r'^#include\s*"([^"]+)"',line)
            if inc: lines.extend(expand(posixpath.normpath(posixpath.join(REL.as_posix(),inc[1]))))
            else: lines.append(line)
        return lines
    return '\n'.join(expand(SOURCE.as_posix()))+'\n'

def compiler(source,spv):
    subprocess.run(['glslangValidator','--quiet','-V','--source-entrypoint','main','-e','main',str(source),'-o',str(spv)],check=True)

def functions(text):
    # glslang -E has removed comments, directives and inactive conditionals.
    expressions = list(re.finditer(r'(?m)^\s*(?:bool|int|uint|float|[biu]?vec[234]|void|[A-Z]\w*)\s+(\w+)\s*\([^;{}]*\)\s*\{',text))
    out=[]
    for expr in expressions:
        n=1
        for token in re.finditer(r'[{}]',text[expr.end():]):
            n+=1 if token[0]=='{' else -1
            if n==0:
                out.append((expr[1],text[expr.start():expr.end()+token.end()].strip()))
                break
        else: raise ValueError(expr[1])
    return out

def reference(source):
    source=one(source,'#define WORLD_CSM_BINDING 21','// independent sun uses full geometry')
    source=one(source,'vec4 incidentRadiance(vec3 origin, vec3 ray, float farT, uint pathIndex)',
               'vec4 incidentRadiance(vec3 origin, vec3 ray, float farT, vec2 skyXi)')
    start=source.index('        WorldLightCandidates candidates=worldLightCandidates(p);')
    end=source.index('            vec3 L, incoming;',start)
    source=source[:start]+'        for (uint i=0u; i<worldLightCount(); ++i) {\n'+source[end:]
    source=one(source,'vec2 xi = fract((float(pathIndex) + 0.5) * vec2(0.754877666, 0.569840291));','vec2 xi = skyXi;')
    source=one(source,'        if (visibility != 1) return false;', '        if (type==0u && visibility<0) ++roiSunUnknown;\n        if (visibility != 1) return false;')
    with tempfile.TemporaryDirectory() as td:
        source_path=Path(td)/'reference.comp'
        source_path.write_text(source)
        pre=subprocess.check_output(['glslangValidator','-E',str(source_path)],text=True)
    defs=functions(pre)
    byname=collections.defaultdict(list)
    for name,body in defs: byname[name].append(body)
    seen=set()
    def add(name):
        if name in seen: return
        seen.add(name)
        for body in byname[name]:
            for other in set(re.findall(r'\b(\w+)\s*\(',body)) & byname.keys(): add(other)
    add('incidentRadiance')
    assert {'analyticDirectionalVisibility','environmentAnyHit','geometryFirstHit','worldHitCoverage','scQueryCardCandidate','worldSkyIncident','worldSurfaceUV'} <= seen
    assert not any(s.startswith(('worldSun','worldAtlas','worldCandidate','worldLightCandidates','spotFootprint')) for s in seen)
    private={'worldEmitterEndpoint','worldClosestBary','worldClosestFront'}
    rename=re.compile(r'\b(?:'+'|'.join(sorted(seen|private))+r')\b')
    copied='\n\n'.join(rename.sub(lambda m:'roi_'+m[0],body) for name,body in defs if name in seen)
    decl='uint roiSunUnknown;\nuvec2 roi_worldEmitterEndpoint=uvec2(0xffffffffu);\nvec2 roi_worldClosestBary;\nbool roi_worldClosestFront;\n'
    return decl+copied+'\n',sorted(seen)

def overlay(product,output):
    # The diagnostic root must provide the same shader resolutions when a Vulkan loader
    # looks up a sibling SPIR-V. Link or copy just the compiled shaders.
    (output/SOURCE.parent).mkdir(parents=True)
    shader_dir=REL.parent
    for source in (product/shader_dir).rglob('*.spv'):
        relative=source.relative_to(product)
        if relative==SOURCE.with_suffix('.comp.spv'):continue
        target=output/relative
        target.parent.mkdir(parents=True,exist_ok=True)
        try: os.link(source.resolve(),target)
        except OSError: shutil.copyfile(source,target)

def build(product,dest):
    spec=json.loads((HERE/'points.json').read_text())
    base=product.resolve(strict=True)
    dest=dest.resolve()
    if dest.exists() or dest.is_relative_to(base/REL.parent):
        raise ValueError('choose a new output outside the shader tree')
    flat=flatten(lambda path:(base/path).read_text())
    def git_source(path):
        return subprocess.check_output(['git','-C',str(REPO),'show',REFERENCE+':'+path],text=True)
    reftext=flatten(git_source)
    if sha(reftext.encode())!=REFERENCE_SHA256: raise ValueError('reference shader SHA mismatch')
    spv=(base/SOURCE).with_suffix('.comp.spv')
    with tempfile.TemporaryDirectory() as td:
        src=Path(td)/'product.comp';rebuilt=Path(td)/'product.spv'
        src.write_text(flat);compiler(src,rebuilt)
        if sha(rebuilt.read_bytes())!=sha(spv.read_bytes()):
            raise ValueError('product source and shipped SPIR-V do not match with the selected glslangValidator')
    copied,symbols=reference(reftext)
    ordinary=one(flat,'void main() {','void productBounce() {')
    prefix='work.state[tileIndex] = '
    if ordinary.count(prefix)!=3: raise ValueError('unexpected diagnostic work marker writes')
    ordinary=ordinary.replace(prefix,'if (tileIndex >= 500u || work.state.length() < 500) '+prefix)
    pixel=[(c[0]+d[0],c[1]+d[1]) for c in spec['roi_centers'].values() for d in spec['offsets']]
    points='const ivec2 roiPixels[20] = ivec2[20]('+','.join(f'ivec2({x},{y})' for x,y in pixel)+');\n'
    for predicate,values in [('Ordinal',spec['motion_ordinals']),('Phase',sorted({(i-1)%16+1 for i in spec['motion_ordinals']}))]:
        points+=f'bool roi{predicate}(uint i) {{return '+' || '.join(f'i=={i}u' for i in values)+';}\n'
    overlay(base,dest)
    target=(dest/SOURCE).with_suffix('.comp.spv')
    generated=ordinary+'\n'+copied+'\n'+points+(HERE/'measure.glsl').read_text()
    with tempfile.TemporaryDirectory() as td:
        src=Path(td)/'oracle.comp';src.write_text(generated);compiler(src,target)
    subprocess.run(['spirv-val',str(target)],check=True)
    def dis(path):return subprocess.check_output(['spirv-dis',str(path)],text=True)
    def api(d):
        return {t:sorted(re.findall(pattern,d)) for t,pattern in {
            'bindings':r'OpDecorate %\S+ Binding (\d+)','sets':r'OpDecorate %\S+ DescriptorSet (\d+)',
            'size':r'OpExecutionMode %main LocalSize ([\d ]+)','capabilities':r'OpCapability (\S+)'}.items()}
    assembly=dis(target)
    assert api(assembly)==api(dis(spv))
    assert len(api(assembly)['bindings'])==22
    assert 'roi_analyticDirectionalVisibility' in assembly and 'roi_environmentAnyHit' in assembly and 'roi_geometryFirstHit' in assembly
    manifest={'reference_git_commit':REFERENCE,'overlay':dest.name,'product':str(base),'product_spv_sha256':sha(spv.read_bytes()),'oracle_spv_sha256':sha(target.read_bytes()),
              'combined_source_sha256':sha(generated.encode()),'frozen_reference_input_sha256':sha(reftext.encode()),
              'frozen_measurement_functions_sha256':sha(copied.encode()),'independent_functions':symbols,'descriptors':api(assembly),
              'spec_sha256':sha((HERE/'points.json').read_bytes()),'dispatch_shader_sha256':sha((HERE/'measure.glsl').read_bytes()),
              'reconstruction_spv_sha256':sha((base/REL/'WorldBounceReconstruct.comp.spv').read_bytes()),'validation':'spirv-val; identical product rebuild and descriptor contract'}
    (dest/'oracle-manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
    print(dest,manifest['oracle_spv_sha256'],len(symbols),'reference functions')

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('output',type=Path,help='new diagnostic shader-root directory')
    p.add_argument('--product-root',type=Path,default=REPO,help='engine checkout or frozen product shader root')
    args=p.parse_args();build(args.product_root,args.output)
