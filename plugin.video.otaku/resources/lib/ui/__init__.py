# client (with urllib, http.client, ssl and http.cookiejar) is imported by most modules but only needed
# when a request is actually made. Loading it lazily keeps those imports out of every plugin call that
# is answered from the cache: the module is set up on first attribute access.
import importlib.util as _util
import sys as _sys


def _lazy(name):
    if name in _sys.modules:
        return
    spec = _util.find_spec(name)
    if spec is None or spec.loader is None:
        return
    spec.loader = _util.LazyLoader(spec.loader)
    module = _util.module_from_spec(spec)
    _sys.modules[name] = module
    spec.loader.exec_module(module)
    globals()[name.rsplit('.', 1)[1]] = module  # as a normal import would set it on the package


_lazy(__name__ + '.client')
