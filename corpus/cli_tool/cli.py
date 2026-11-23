import argparse

import commands_build
import commands_init
from logging_utils import log


def main(argv=None):
    parser = argparse.ArgumentParser(prog='tool')
    parser.add_argument('command', choices=['init', 'build'])
    args = parser.parse_args(argv)
    log(f'running {args.command}')
    return commands_init.run() if args.command == 'init' else commands_build.run()


if __name__ == '__main__':
    main()
