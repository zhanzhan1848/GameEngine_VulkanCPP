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
