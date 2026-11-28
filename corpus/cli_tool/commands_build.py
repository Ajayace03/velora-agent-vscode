from config import DEFAULTS
import logging_utils


def run():
    logging_utils.log('build')
    return DEFAULTS['target']
