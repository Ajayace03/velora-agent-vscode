import core.engine
import util.text as t


def make():
    return core.engine.run('x') + [t.shout('y')]
