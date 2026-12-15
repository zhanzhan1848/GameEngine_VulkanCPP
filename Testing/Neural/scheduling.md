# Neural scheduling and device transfers

The host schedules bounded work with `AsyncQueue::RunOne` after reserving an execution
slot. It keeps each callback active until the corresponding execution completes. Foreground
work takes priority over queued background work. Capacity includes results awaiting a poll,
and input leases have a separate byte budget. A successful poll consumes its ticket. Scene,
owner, source and target stamps let the consumer reject superseded results.

The public cross-platform gate covers saturation, byte limits, ordering, cancellation,
device loss with queued and in-flight work, and 20 generations. A device-backed test is
available through `-DPRIMAL_TEST_NEURAL_METAL_TRANSFER=ON` with
`-DPRIMAL_TEST_NEURAL_ASYNC=ON`. Run `ctest -V -R NeuralMetalTransfer` on a host with Metal.
Its readback of one result value is explicit test instrumentation. On the Apple M4 Pro it
completed 60 affine dispatches using the same command queue, including 160 staged input
bytes over 20 generations.

The Metal test exercises isolated compute workloads with render, simulation, and offline
request identities. Full production workload contention and native Vulkan/D3D12/Dawn
transfer performance require device-specific runs.
