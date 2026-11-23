import json
import os
from pathlib import Path

from features import build
from model import fit

CONFIG = json.loads(Path('config.json').read_text())

if __name__ == '__main__':
    seed = int(os.getenv('SEED', '0'))
    print(fit(build([1, 2, 3]), CONFIG['epochs'], seed))
