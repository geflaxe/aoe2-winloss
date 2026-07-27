"""Root conftest.py -- makes the project importable during tests.

Mechanism: pytest's default import mode is "prepend". When pytest discovers a
``conftest.py`` it imports it as a top-level module, and to do that it inserts
the file's directory (its "basedir": the nearest parent without an
``__init__.py``) at the front of ``sys.path``. Because this file sits at the
project root, the root is prepended to ``sys.path`` *before any test module is
imported* -- which is what lets the tests ``import aoe2winloss`` (the package
lives at the root).

The ``tests/`` directory likewise has no ``__init__.py``, so pytest prepends it
too; that is why the test modules can ``import support`` (``tests/support.py``).

This file intentionally defines no fixtures or code -- its mere presence at the
root is the whole point.
"""
