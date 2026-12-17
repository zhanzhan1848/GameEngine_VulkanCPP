# Read-only native simulation forecasting

`ForecastSession` runs a fixed affine extrapolator through the shared CPU Neural
runtime. Observations carry domain, owner, generation, topology, actual device, native
time and world step. A forecast is scored only when the matching target observation
arrives. Smoke density is clamped to the physical nonnegative range. Forecast values are
returned to the observer as diagnostics and never enter a solve.

The `neural-simulation` headless tool runs a fixed-case native Jolt, XPBD, liquid and
volumetric smoke replay. Build it with `-DPRIMAL_ENABLE_SOFT_BODY=ON` and run
`ctest --test-dir <build> -C Release -V -R '^NeuralNativeReadOnly$'`. The independent
contract test uses `-DPRIMAL_TEST_NEURAL_FORECAST=ON` in `Testing/Neural`.

The headless validation compares 42 committed states and contact sequences per run. It
repeats the same inputs with the forecast off, on and faulted, at direct, 30, 60 and 120 Hz
host scheduling. The cloth case resets, changes anchors and changes topology with pending
forecasts. Water and smoke pause, accelerate and resume on separate domain clocks. Water
records mass and the native density error, and compares a fixed-region surface and mean
velocity. Smoke compares the raw density grid and reports its integrated amount and front.
The driven rigid hinge travels 1.83 rad about a fixed axis and crosses the pose angle wrap.
One-step angular RMSE stayed below 2.6×10⁻⁷ rad locally, including injected observer faults.

The Apple M4 Pro native replay matched all step digests and observed 26 rigid and 36
cloth contacts per run. The observed maximum RMSE across modes was 5.33 mm for rigid
position, 4.88 mm for cloth position, 12.72 mm for the water surface and 0.000132 kg/m³
for smoke density. The headless CPU replay exercises a GPU request without a device and
reports the CPU fallback reason.

With an available native device, enable `-DPRIMAL_TEST_NEURAL_FLUID_GPU=ON` and run
`ctest --test-dir <build> -C Release -V -R '^NeuralFluidDeviceReadOnly$'`. The Metal
run sampled 16 water observations through a single CPU → Metal → CPU session with
matching mass, time and top surface, including seven calls on Metal. Smoke used seven
Metal calls between CPU periods and rejected four mismatched forecasts as the device and
cadence changed. Its maximum per-frame CPU/GPU field RMSE was 1.08×10⁻⁹ kg/m³. This
device run uses the native high-fidelity smoke field.

Pass `--neural-observation <file.csv>` to Player to record rigid and cloth positions,
the top liquid surface, or smoke density probes for a loaded fluid case. The observer
runs after committed logic and before world requests can replace the active scene. The
CSV identifies matched or rejected predictions and their source, target, and units.
`verify_player_observation.py` checks a scene switch in a packaged world and checks the
rigid and cloth observations in headless Player. Its `--fluids` option requires the
normal rendered Player shader assets. It verifies that water and smoke native state
traces are byte-identical with and without observations. The small smoke probes in the
Player log complement the full-grid headless device comparison above.

The live editor viewport remains a separate integration case.
