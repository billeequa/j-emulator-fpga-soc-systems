"""Clocked scalar state recurrence. param is the integration step in seconds.
The model is externally driven by a and b and keeps state in old.
"""
def evaluate(a, b, time_ps, old, param):
    return old + param * (a - b * old)
