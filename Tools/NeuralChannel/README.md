# Plane-channel inference sample

This CPU sample uses steady, fully developed flow between stationary plates.
The case uses H = 0.01 m, L = 0.1 m, viscosity = 0.001 Pa·s, pressure drop
= 0.1 Pa, density = 1000 kg/m³ and zero outlet gauge pressure.

```sh
cmake -S Tools/NeuralChannel -B neural-channel-build -DCMAKE_BUILD_TYPE=Release
cmake --build neural-channel-build --config Release
neural-channel-build/neural-channel check-field reference.csv
```

The reference CSV begins with
`plane-channel-steady-v1,H_m,L_m,mu_Pa_s,deltaP_Pa,rho_kg_m3,outletGauge_Pa`,
followed by the six numeric parameters. Then use `x_m,y_m,u_m_s,v_m_s,p_Pa`
and 65 evenly spaced rows across y at each of x = 0, L/2 and L.
The tool compares profile velocity, outlet-referenced pressure and the
flow per unit width at the three sections. The executable requires only
the system C++ runtime.

The N3a test independently generates the analytic field in FP64 and checks
swapped axes, millimetres, scaled velocity and shifted outlet pressure.
Its separate affine-network test checks the normalized coordinate input
and the three named output channels through the CPU session.

```sh
cmake -S Testing/Neural -B neural-tests -DCMAKE_BUILD_TYPE=Release -DPRIMAL_TEST_NEURAL_CHANNEL=ON
cmake --build neural-tests --config Release
ctest --test-dir neural-tests -C Release --output-on-failure --no-tests=error -R NeuralChannel
```

## Trained PINN

Use `predict` with the exported dense v3 model. The points CSV uses the
same case header and parameter row as the reference file. The data header is
`x_m,y_m`. Output contains the original SI positions, both velocity
components in m/s and pressure in Pa.

```sh
neural-channel-build/neural-channel predict \
  EngineTest/assets/Neural/PlaneChannel/plane_channel.pnn points.csv
```

The PyTorch training entry point is
`python ContentTools/neural/train_plane_channel.py <output-directory> --seed 37`.
It uses float64 automatic differentiation for continuity, streamwise and
transverse momentum, and the boundary losses. The separate float32 export
includes training provenance and PyTorch prediction vectors. The CPU process
uses the exported weights and the declared coordinate transform.

The independent test compares 33,153 interior points, 514 wall samples and
three flow sections. The acceptance limits are 1% for relative L2 velocity
and pressure, 1% for each section flow and the inlet–outlet difference, and
0.5% of centreline speed for wall and transverse velocity. The training
fixture has relative L2 velocity error 0.139%, pressure error 0.168% and
maximum section-flow error 0.023%.
