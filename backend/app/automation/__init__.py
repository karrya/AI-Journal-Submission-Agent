"""Controlled registration and external submission automation boundaries.

Only explicitly configured adapters may implement these protocols. Workers own
transaction boundaries; adapters never decide whether a final action is replayable.
"""
