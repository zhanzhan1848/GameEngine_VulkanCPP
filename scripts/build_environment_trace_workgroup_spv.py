#!/usr/bin/env python3
from build_environment_pair_spv import build


if __name__ == '__main__':
    build('EnvironmentVisibility_trace_wg32.comp.spv', '-DENV_TRACE_WG32=1')
