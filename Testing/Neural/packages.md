# Project models and portable packages

The editor imports each revision into `Content/Neural/<asset>/r<revision>` with its source,
license, input and output schemas, project identity and weight digest. Select a revision in the
Content Browser or use the `neural.model` commands. Selection participates in editor undo
and project save. External training clients use `neural.job.submit` for a project-private
job directory and `neural.job.status`, `neural.job.cancel` and `neural.job.complete` for
the job record. The plane-channel trainer writes `checkpoint.pt` with
`--save-adam-checkpoint`. Submit a child job with the same input revision and pass
`--resume-adam <parent-directory>/checkpoint.pt` to restore Adam state into the child
directory. Work in `NeuralWorkspace` stays local to the authoring project.

The portable Player path supports the qualified dense plane-channel model. A required
dependency uses scene format v3 and terminates startup if validation fails. Optional bindings
can run with the built-in scene behavior if the selected package is unavailable. Existing
scenes remain loadable. The model index and its referenced resources stay inside the bundle.

Run the editor regression and native loader on the public fixture.

```sh
dotnet test PrimalEditor_Avalonia.Tests -c DebugEditor \
  -p:_PrimalEditorAvaloniaWrapDone=true \
  --filter 'FullyQualifiedName~NeuralModelTests|FullyQualifiedName~CliSchemaSnapshotTests'
cmake -S Testing/Neural -B neural-build -DCMAKE_BUILD_TYPE=Release
cmake --build neural-build --config Release --parallel
ctest --test-dir neural-build -C Release -R UnitNeuralRuntimePackage --output-on-failure
```

`verify_portable_player.py` runs the official offline builder for the standalone scene and
world exports, moves both packages away from the authored project, runs two logic steps in
each, and checks that altered required weights fail startup.
