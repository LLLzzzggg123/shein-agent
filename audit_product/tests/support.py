"""Compatibility helper for context managers on Python 3.10."""


def enter(test, manager):
    """Enter a context manager and register its exit with the test cleanup stack."""
    value = manager.__enter__()
    test.addCleanup(manager.__exit__, None, None, None)
    return value
