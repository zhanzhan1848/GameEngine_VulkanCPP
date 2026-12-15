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

The Apple M4 Pro native replay matched all step digests and observed 26 rigid and 36
cloth contacts per run. The observed maximum RMSE across modes was 5.33 mm for rigid
position, 4.88 mm for cloth position, 12.72 mm for the water surface and 0.000132 kg/m³
for smoke density. The water GPU request exercised CPU fallback with a visible reason.
Actual GPU fluid device switching, angle prediction under rotation, and integration into
the production scene and editor host lifecycle require their own validation.
