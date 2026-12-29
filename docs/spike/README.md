# Phase 0 prototype

Throwaway code that proved the design in [PLAN.md](../../PLAN.md). Read it before writing the real thing, and
delete each part once the bridge replaces it. It is not packaged, tested or held to the quality gates.

- `shim.c`, `workspace/`, `setup.py`: a working extension. With `blood` on the path,
  `python setup.py build_ext --inplace`, then `import demo`.
- `probes/derive-at-run-time.blood`: a derive called as a normal function, so `blood-cov` can measure it.
- `probes/lossless-tokens.blood`: the compiler's parser used from a tool. It only builds inside a Blood checkout.
- `probes/gil-effect.blood`: what the compiler does and doesn't check about the GIL. `bad1` is refused, as it
  should be. `bad2` compiles, and shouldn't.
