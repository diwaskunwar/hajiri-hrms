"""Migration modules by name: a number can change when branches are merged and re-chained, the name does not."""
import importlib
import pkgutil

import hajiri.db.migrations as _pkg


def migration_module(name: str):
    """The hajiri migration module called NNNN_<name>, e.g. migration_module('audit_integrity')."""
    found = [m.name for m in pkgutil.iter_modules(_pkg.__path__) if m.name.split('_', 1)[-1] == name]
    assert len(found) == 1, (name, found)
    return importlib.import_module(f'{_pkg.__name__}.{found[0]}')
