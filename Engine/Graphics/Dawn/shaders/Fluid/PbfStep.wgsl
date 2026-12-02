struct ParameterBuffer {
    boundsMinimum: vec4<f32>,
    boundsMaximum: vec4<f32>,
    gravityAndRestDensity: vec4<f32>,
    fluid: vec4<f32>,
    counts: vec4<f32>,
}

struct Sphere {
    centerRadius: vec4<f32>,
}

struct ObstacleBuffer {
    obstacles: array<Sphere>,
}

struct Particle {
    px: f32,
    py: f32,
    pz: f32,
    vx: f32,
    vy: f32,
    vz: f32,
    massKg: f32,
}

struct ParticleBuffer {
    particles: array<Particle>,
}

@group(0) @binding(1)
var<storage> params: ParameterBuffer;
@group(0) @binding(2)
var<storage> unnamed: ObstacleBuffer;
var<private> gl_LocalInvocationID_1: vec3<u32>;
@group(0) @binding(0)
var<storage, read_write> unnamed_1: ParticleBuffer;
var<workgroup> predictedMass: array<vec4<f32>, 64>;
var<workgroup> lambda: array<f32, 64>;

fn safeNormal_u0028_vf3_u003b_f1_u003b(value: ptr<function, vec3<f32>>, magnitude: ptr<function, f32>) -> vec3<f32> {
    var local: vec3<f32>;

    let _e46 = (*magnitude);
    if (_e46 > 0.00000001f) {
        let _e48 = (*value);
        let _e49 = (*magnitude);
        local = (_e48 / vec3(_e49));
    } else {
        local = vec3<f32>(0f, 1f, 0f);
    }
    let _e52 = local;
    return _e52;
}

fn quantizePosition_u0028_vf3_u003b(value_1: ptr<function, vec3<f32>>) -> vec3<f32> {
    let _e44 = (*value_1);
    let _e46 = (*value_1);
    return ((sign(_e44) * floor(((abs(_e46) / vec3(0.000015258789f)) + vec3(0.5f)))) * 0.000015258789f);
}

fn positionFeasible_u0028_vf3_u003b_f1_u003b_u1_u003b(position: ptr<function, vec3<f32>>, radius: ptr<function, f32>, obstacleCount: ptr<function, u32>) -> bool {
    var axis: u32;
    var j: u32;
    var sphere: vec4<f32>;
    var phi_181_: bool;

    axis = 0u;
    loop {
        let _e49 = axis;
        if (_e49 < 3u) {
            let _e51 = axis;
            let _e53 = (*position)[_e51];
            let _e54 = axis;
            let _e57 = params.boundsMinimum[_e54];
            let _e58 = (*radius);
            let _e61 = (_e53 < ((_e57 + _e58) - 0.00001f));
            phi_181_ = _e61;
            if !(_e61) {
                let _e63 = axis;
                let _e65 = (*position)[_e63];
                let _e66 = axis;
                let _e69 = params.boundsMaximum[_e66];
                let _e70 = (*radius);
                phi_181_ = (_e65 > ((_e69 - _e70) + 0.00001f));
            }
            let _e75 = phi_181_;
            if _e75 {
                return false;
            }
            continue;
        } else {
            break;
        }
        continuing {
            let _e76 = axis;
            axis = (_e76 + bitcast<u32>(1i));
        }
    }
    j = 0u;
    loop {
        let _e79 = j;
        let _e80 = (*obstacleCount);
        if (_e79 < _e80) {
            let _e82 = j;
            let _e86 = unnamed.obstacles[_e82].centerRadius;
            sphere = _e86;
            let _e87 = (*position);
            let _e88 = sphere;
            let _e93 = sphere[3u];
            let _e94 = (*radius);
            if (length((_e87 - _e88.xyz)) < ((_e93 + _e94) - 0.00001f)) {
                return false;
            }
            continue;
        } else {
            break;
        }
        continuing {
            let _e98 = j;
            j = (_e98 + bitcast<u32>(1i));
        }
    }
    return true;
}

fn projectPositionConstraints_u0028_vf3_u003b_f1_u003b_u1_u003b(position_1: ptr<function, vec3<f32>>, radius_1: ptr<function, f32>, obstacleCount_1: ptr<function, u32>) -> bool {
    var iteration: u32;
    var before: vec3<f32>;
    var j_1: u32;
    var sphere_1: vec4<f32>;
    var offset: vec3<f32>;
    var distance_: f32;
    var minimumDistance: f32;
    var param: vec3<f32>;
    var param_1: f32;
    var param_2: vec3<f32>;
    var param_3: f32;
    var param_4: u32;
    var motion: vec3<f32>;
    var param_5: vec3<f32>;
    var param_6: f32;
    var param_7: u32;

    iteration = 0u;
    loop {
        let _e62 = iteration;
        if (_e62 < 64u) {
            let _e64 = (*position_1);
            before = _e64;
            let _e65 = (*position_1);
            let _e67 = params.boundsMinimum;
            let _e69 = (*radius_1);
            let _e73 = params.boundsMaximum;
            let _e75 = (*radius_1);
            (*position_1) = clamp(_e65, (_e67.xyz + vec3(_e69)), (_e73.xyz - vec3(_e75)));
            j_1 = 0u;
            loop {
                let _e79 = j_1;
                let _e80 = (*obstacleCount_1);
                if (_e79 < _e80) {
                    let _e82 = j_1;
                    let _e86 = unnamed.obstacles[_e82].centerRadius;
                    sphere_1 = _e86;
                    let _e87 = (*position_1);
                    let _e88 = sphere_1;
                    offset = (_e87 - _e88.xyz);
                    let _e91 = offset;
                    distance_ = length(_e91);
                    let _e94 = sphere_1[3u];
                    let _e95 = (*radius_1);
                    minimumDistance = (_e94 + _e95);
                    let _e97 = distance_;
                    let _e98 = minimumDistance;
                    if (_e97 < _e98) {
                        let _e100 = sphere_1;
                        let _e102 = offset;
                        param = _e102;
                        let _e103 = distance_;
                        param_1 = _e103;
                        let _e104 = safeNormal_u0028_vf3_u003b_f1_u003b((&param), (&param_1));
                        let _e105 = minimumDistance;
                        (*position_1) = (_e100.xyz + (_e104 * _e105));
                    }
                    continue;
                } else {
                    break;
                }
                continuing {
                    let _e108 = j_1;
                    j_1 = (_e108 + bitcast<u32>(1i));
                }
            }
            let _e111 = (*position_1);
            param_2 = _e111;
            let _e112 = (*radius_1);
            param_3 = _e112;
            let _e113 = (*obstacleCount_1);
            param_4 = _e113;
            let _e114 = positionFeasible_u0028_vf3_u003b_f1_u003b_u1_u003b((&param_2), (&param_3), (&param_4));
            if _e114 {
                return true;
            }
            let _e115 = (*position_1);
            let _e116 = before;
            motion = (_e115 - _e116);
            let _e118 = motion;
            let _e119 = motion;
            if (dot(_e118, _e119) <= 0.00000000000001f) {
                break;
            }
            continue;
        } else {
            break;
        }
        continuing {
            let _e122 = iteration;
            iteration = (_e122 + bitcast<u32>(1i));
        }
    }
    let _e125 = (*position_1);
    param_5 = _e125;
    let _e126 = (*radius_1);
    param_6 = _e126;
    let _e127 = (*obstacleCount_1);
    param_7 = _e127;
    let _e128 = positionFeasible_u0028_vf3_u003b_f1_u003b_u1_u003b((&param_5), (&param_6), (&param_7));
    return _e128;
}

fn spikyGradient_u0028_vf3_u003b_f1_u003b_f1_u003b(difference: ptr<function, vec3<f32>>, distance_1: ptr<function, f32>, radius_2: ptr<function, f32>) -> vec3<f32> {
    var coefficient: f32;

    let _e47 = (*distance_1);
    let _e49 = (*distance_1);
    let _e50 = (*radius_2);
    if ((_e47 <= 0.000001f) || (_e49 >= _e50)) {
        return vec3<f32>(0f, 0f, 0f);
    }
    let _e53 = (*radius_2);
    coefficient = (-45f / (3.1415927f * pow(_e53, 6f)));
    let _e57 = (*difference);
    let _e58 = coefficient;
    let _e59 = (*radius_2);
    let _e60 = (*distance_1);
    let _e63 = (*radius_2);
    let _e64 = (*distance_1);
    let _e67 = (*distance_1);
    return (_e57 * (((_e58 * (_e59 - _e60)) * (_e63 - _e64)) / _e67));
}

fn poly6_u0028_f1_u003b_f1_u003b(distanceSquared: ptr<function, f32>, radius_3: ptr<function, f32>) -> f32 {
    var radiusSquared: f32;
    var term: f32;

    let _e47 = (*radius_3);
    let _e48 = (*radius_3);
    radiusSquared = (_e47 * _e48);
    let _e50 = (*distanceSquared);
    let _e51 = radiusSquared;
    if (_e50 >= _e51) {
        return 0f;
    }
    let _e53 = radiusSquared;
    let _e54 = (*distanceSquared);
    term = (_e53 - _e54);
    let _e56 = (*radius_3);
    let _e60 = term;
    let _e62 = term;
    let _e64 = term;
    return ((((315f / (201.06194f * pow(_e56, 9f))) * _e60) * _e62) * _e64);
}

fn main_1() {
    var i: u32;
    var count: u32;
    var live: bool;
    var h: f32;
    var radius_4: f32;
    var dt: f32;
    var damping: f32;
    var restDensity: f32;
    var previous: vec3<f32>;
    var p: Particle;
    var reference: f32;
    var param_8: f32;
    var param_9: f32;
    var iteration_1: u32;
    var solve: bool;
    var density: f32;
    var param_10: f32;
    var param_11: f32;
    var gradientSum: vec3<f32>;
    var gradientSquares: f32;
    var j_2: u32;
    var d: vec3<f32>;
    var param_12: f32;
    var param_13: f32;
    var grad: vec3<f32>;
    var param_14: vec3<f32>;
    var param_15: f32;
    var param_16: f32;
    var delta: vec3<f32>;
    var j_3: u32;
    var d_1: vec3<f32>;
    var distance_2: f32;
    var ratio: f32;
    var param_17: f32;
    var param_18: f32;
    var pressure: f32;
    var param_19: vec3<f32>;
    var param_20: f32;
    var param_21: f32;
    var obstacleCount_2: u32;
    var position_2: vec3<f32>;
    var valid: bool;
    var param_22: vec3<f32>;
    var param_23: f32;
    var param_24: u32;
    var param_25: vec3<f32>;
    var param_26: vec3<f32>;
    var param_27: f32;
    var param_28: u32;
    var position_3: vec3<f32>;
    var velocity: vec3<f32>;
    var j_4: u32;
    var sphere_2: vec4<f32>;
    var d_2: vec3<f32>;
    var distance_3: f32;
    var n: vec3<f32>;
    var param_29: vec3<f32>;
    var param_30: f32;
    var normalSpeed: f32;
    var axis_1: u32;
    var phi_464_: bool;
    var phi_679_: bool;
    var phi_791_: bool;
    var phi_811_: bool;
    var phi_812_: bool;

    let _e104 = gl_LocalInvocationID_1[0u];
    i = _e104;
    let _e107 = params.counts[0u];
    count = u32(_e107);
    let _e109 = i;
    let _e110 = count;
    live = (_e109 < _e110);
    let _e114 = params.fluid[0u];
    h = _e114;
    let _e117 = params.fluid[1u];
    radius_4 = _e117;
    let _e120 = params.fluid[2u];
    dt = _e120;
    let _e123 = params.fluid[3u];
    damping = _e123;
    let _e126 = params.gravityAndRestDensity[3u];
    restDensity = _e126;
    previous = vec3<f32>(0f, 0f, 0f);
    let _e127 = live;
    if _e127 {
        let _e128 = i;
        let _e131 = unnamed_1.particles[_e128];
        p.px = _e131.px;
        p.py = _e131.py;
        p.pz = _e131.pz;
        p.vx = _e131.vx;
        p.vy = _e131.vy;
        p.vz = _e131.vz;
        p.massKg = _e131.massKg;
        let _e147 = p.px;
        let _e149 = p.py;
        let _e151 = p.pz;
        previous = vec3<f32>(_e147, _e149, _e151);
        let _e153 = i;
        let _e154 = previous;
        let _e156 = p.vx;
        let _e158 = p.vy;
        let _e160 = p.vz;
        let _e162 = dt;
        let _e166 = params.gravityAndRestDensity;
        let _e168 = dt;
        let _e169 = dt;
        let _e172 = ((_e154 + (vec3<f32>(_e156, _e158, _e160) * _e162)) + (_e166.xyz * (_e168 * _e169)));
        let _e174 = p.massKg;
        predictedMass[_e153] = vec4<f32>(_e172.x, _e172.y, _e172.z, _e174);
    }
    workgroupBarrier();
    let _e180 = h;
    let _e182 = h;
    param_8 = ((0.09f * _e180) * _e182);
    let _e184 = h;
    param_9 = _e184;
    let _e185 = poly6_u0028_f1_u003b_f1_u003b((&param_8), (&param_9));
    reference = max(_e185, 0.000001f);
    iteration_1 = 0u;
    loop {
        let _e187 = iteration_1;
        if (_e187 < 32u) {
            let _e189 = live;
            phi_464_ = _e189;
            if _e189 {
                let _e190 = iteration_1;
                let _e193 = params.counts[1u];
                phi_464_ = (_e190 < u32(_e193));
            }
            let _e197 = phi_464_;
            solve = _e197;
            let _e198 = solve;
            if _e198 {
                let _e199 = i;
                let _e202 = predictedMass[_e199][3u];
                param_10 = 0f;
                let _e203 = h;
                param_11 = _e203;
                let _e204 = poly6_u0028_f1_u003b_f1_u003b((&param_10), (&param_11));
                density = (_e202 * _e204);
                gradientSum = vec3<f32>(0f, 0f, 0f);
                gradientSquares = 0f;
                j_2 = 0u;
                loop {
                    let _e206 = j_2;
                    let _e207 = count;
                    if (_e206 < _e207) {
                        let _e209 = j_2;
                        let _e210 = i;
                        if (_e209 == _e210) {
                            continue;
                        }
                        let _e212 = i;
                        let _e214 = predictedMass[_e212];
                        let _e216 = j_2;
                        let _e218 = predictedMass[_e216];
                        d = (_e214.xyz - _e218.xyz);
                        let _e221 = j_2;
                        let _e224 = predictedMass[_e221][3u];
                        let _e225 = d;
                        let _e226 = d;
                        param_12 = dot(_e225, _e226);
                        let _e228 = h;
                        param_13 = _e228;
                        let _e229 = poly6_u0028_f1_u003b_f1_u003b((&param_12), (&param_13));
                        let _e231 = density;
                        density = (_e231 + (_e224 * _e229));
                        let _e233 = d;
                        let _e235 = d;
                        param_14 = _e235;
                        param_15 = length(_e233);
                        let _e236 = h;
                        param_16 = _e236;
                        let _e237 = spikyGradient_u0028_vf3_u003b_f1_u003b_f1_u003b((&param_14), (&param_15), (&param_16));
                        let _e238 = j_2;
                        let _e241 = predictedMass[_e238][3u];
                        let _e242 = restDensity;
                        grad = (_e237 * (_e241 / _e242));
                        let _e245 = grad;
                        let _e246 = gradientSum;
                        gradientSum = (_e246 + _e245);
                        let _e248 = grad;
                        let _e249 = grad;
                        let _e251 = gradientSquares;
                        gradientSquares = (_e251 + dot(_e248, _e249));
                        continue;
                    } else {
                        break;
                    }
                    continuing {
                        let _e253 = j_2;
                        j_2 = (_e253 + bitcast<u32>(1i));
                    }
                }
                let _e256 = i;
                let _e257 = density;
                let _e258 = restDensity;
                let _e263 = gradientSquares;
                let _e264 = gradientSum;
                let _e265 = gradientSum;
                lambda[_e256] = (-(max(0f, ((_e257 / _e258) - 1.02f))) / ((_e263 + dot(_e264, _e265)) + 0.000001f));
            }
            workgroupBarrier();
            delta = vec3<f32>(0f, 0f, 0f);
            let _e271 = solve;
            if _e271 {
                j_3 = 0u;
                loop {
                    let _e272 = j_3;
                    let _e273 = count;
                    if (_e272 < _e273) {
                        let _e275 = j_3;
                        let _e276 = i;
                        if (_e275 == _e276) {
                            continue;
                        }
                        let _e278 = i;
                        let _e280 = predictedMass[_e278];
                        let _e282 = j_3;
                        let _e284 = predictedMass[_e282];
                        d_1 = (_e280.xyz - _e284.xyz);
                        let _e287 = d_1;
                        distance_2 = length(_e287);
                        let _e289 = distance_2;
                        let _e290 = h;
                        if (_e289 >= _e290) {
                            continue;
                        }
                        let _e292 = distance_2;
                        let _e293 = distance_2;
                        param_17 = (_e292 * _e293);
                        let _e295 = h;
                        param_18 = _e295;
                        let _e296 = poly6_u0028_f1_u003b_f1_u003b((&param_17), (&param_18));
                        let _e297 = reference;
                        ratio = (_e296 / _e297);
                        let _e299 = i;
                        let _e301 = lambda[_e299];
                        let _e302 = j_3;
                        let _e304 = lambda[_e302];
                        let _e306 = ratio;
                        pressure = ((_e301 + _e304) - (0.00001f * pow(_e306, 4f)));
                        let _e310 = d_1;
                        param_19 = _e310;
                        let _e311 = distance_2;
                        param_20 = _e311;
                        let _e312 = h;
                        param_21 = _e312;
                        let _e313 = spikyGradient_u0028_vf3_u003b_f1_u003b_f1_u003b((&param_19), (&param_20), (&param_21));
                        let _e314 = j_3;
                        let _e317 = predictedMass[_e314][3u];
                        let _e318 = pressure;
                        let _e320 = restDensity;
                        let _e323 = delta;
                        delta = (_e323 + (_e313 * ((_e317 * _e318) / _e320)));
                        continue;
                    } else {
                        break;
                    }
                    continuing {
                        let _e325 = j_3;
                        j_3 = (_e325 + bitcast<u32>(1i));
                    }
                }
            }
            workgroupBarrier();
            let _e328 = solve;
            if _e328 {
                let _e331 = params.counts[2u];
                obstacleCount_2 = u32(_e331);
                let _e333 = i;
                let _e335 = predictedMass[_e333];
                let _e337 = delta;
                position_2 = (_e335.xyz + _e337);
                let _e339 = position_2;
                param_22 = _e339;
                let _e340 = radius_4;
                param_23 = _e340;
                let _e341 = obstacleCount_2;
                param_24 = _e341;
                let _e342 = projectPositionConstraints_u0028_vf3_u003b_f1_u003b_u1_u003b((&param_22), (&param_23), (&param_24));
                let _e343 = param_22;
                position_2 = _e343;
                valid = _e342;
                let _e344 = position_2;
                param_25 = _e344;
                let _e345 = quantizePosition_u0028_vf3_u003b((&param_25));
                position_2 = _e345;
                let _e346 = valid;
                phi_679_ = _e346;
                if _e346 {
                    let _e347 = position_2;
                    param_26 = _e347;
                    let _e348 = radius_4;
                    param_27 = _e348;
                    let _e349 = obstacleCount_2;
                    param_28 = _e349;
                    let _e350 = projectPositionConstraints_u0028_vf3_u003b_f1_u003b_u1_u003b((&param_26), (&param_27), (&param_28));
                    let _e351 = param_26;
                    position_2 = _e351;
                    phi_679_ = _e350;
                }
                let _e353 = phi_679_;
                valid = _e353;
                let _e354 = valid;
                if !(_e354) {
                    // Keep the output finite and make host validation reject
                    // this step atomically without a compile-time NaN bitcast.
                    unnamed_1.particles[i].massKg = -1f;
                    position_2 = previous;
                }
                let _e358 = i;
                let _e359 = position_2;
                predictedMass[_e358][0u] = _e359.x;
                predictedMass[_e358][1u] = _e359.y;
                predictedMass[_e358][2u] = _e359.z;
            }
            workgroupBarrier();
            continue;
        } else {
            break;
        }
        continuing {
            let _e369 = iteration_1;
            iteration_1 = (_e369 + bitcast<u32>(1i));
        }
    }
    let _e372 = live;
    if _e372 {
        let _e373 = i;
        let _e375 = predictedMass[_e373];
        position_3 = _e375.xyz;
        let _e377 = position_3;
        let _e378 = previous;
        let _e380 = dt;
        velocity = ((_e377 - _e378) / vec3(_e380));
        j_4 = 0u;
        loop {
            let _e383 = j_4;
            let _e386 = params.counts[2u];
            if (_e383 < u32(_e386)) {
                let _e389 = j_4;
                let _e393 = unnamed.obstacles[_e389].centerRadius;
                sphere_2 = _e393;
                let _e394 = position_3;
                let _e395 = sphere_2;
                d_2 = (_e394 - _e395.xyz);
                let _e398 = d_2;
                distance_3 = length(_e398);
                let _e400 = d_2;
                param_29 = _e400;
                let _e401 = distance_3;
                param_30 = _e401;
                let _e402 = safeNormal_u0028_vf3_u003b_f1_u003b((&param_29), (&param_30));
                n = _e402;
                let _e403 = velocity;
                let _e404 = n;
                normalSpeed = dot(_e403, _e404);
                let _e406 = distance_3;
                let _e408 = sphere_2[3u];
                let _e409 = radius_4;
                let _e413 = normalSpeed;
                if ((_e406 <= ((_e408 + _e409) + 0.00001f)) && (_e413 < 0f)) {
                    let _e416 = n;
                    let _e417 = damping;
                    let _e419 = normalSpeed;
                    let _e422 = velocity;
                    velocity = (_e422 - (_e416 * ((1f + _e417) * _e419)));
                }
                continue;
            } else {
                break;
            }
            continuing {
                let _e424 = j_4;
                j_4 = (_e424 + bitcast<u32>(1i));
            }
        }
        axis_1 = 0u;
        loop {
            let _e427 = axis_1;
            if (_e427 < 3u) {
                let _e429 = axis_1;
                let _e431 = position_3[_e429];
                let _e432 = axis_1;
                let _e435 = params.boundsMinimum[_e432];
                let _e436 = radius_4;
                let _e439 = (_e431 <= ((_e435 + _e436) + 0.00001f));
                phi_791_ = _e439;
                if _e439 {
                    let _e440 = axis_1;
                    let _e442 = velocity[_e440];
                    phi_791_ = (_e442 < 0f);
                }
                let _e445 = phi_791_;
                phi_812_ = _e445;
                if !(_e445) {
                    let _e447 = axis_1;
                    let _e449 = position_3[_e447];
                    let _e450 = axis_1;
                    let _e453 = params.boundsMaximum[_e450];
                    let _e454 = radius_4;
                    let _e457 = (_e449 >= ((_e453 - _e454) - 0.00001f));
                    phi_811_ = _e457;
                    if _e457 {
                        let _e458 = axis_1;
                        let _e460 = velocity[_e458];
                        phi_811_ = (_e460 > 0f);
                    }
                    let _e463 = phi_811_;
                    phi_812_ = _e463;
                }
                let _e465 = phi_812_;
                if _e465 {
                    let _e466 = axis_1;
                    let _e467 = damping;
                    let _e470 = velocity[_e466];
                    velocity[_e466] = (_e470 * -(_e467));
                }
                continue;
            } else {
                break;
            }
            continuing {
                let _e473 = axis_1;
                axis_1 = (_e473 + bitcast<u32>(1i));
            }
        }
        let _e476 = i;
        let _e478 = position_3[0u];
        unnamed_1.particles[_e476].px = _e478;
        let _e482 = i;
        let _e484 = position_3[1u];
        unnamed_1.particles[_e482].py = _e484;
        let _e488 = i;
        let _e490 = position_3[2u];
        unnamed_1.particles[_e488].pz = _e490;
        let _e494 = i;
        let _e496 = velocity[0u];
        unnamed_1.particles[_e494].vx = _e496;
        let _e500 = i;
        let _e502 = velocity[1u];
        unnamed_1.particles[_e500].vy = _e502;
        let _e506 = i;
        let _e508 = velocity[2u];
        unnamed_1.particles[_e506].vz = _e508;
    }
    return;
}

@compute @workgroup_size(64, 1, 1)
fn main(@builtin(local_invocation_id) gl_LocalInvocationID: vec3<u32>) {
    gl_LocalInvocationID_1 = gl_LocalInvocationID;
    main_1();
}
