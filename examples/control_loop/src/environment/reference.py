"""Independent floating-point PI, same sample cadence and output rails."""
integral = 0.0
LOW, HIGH = -1.0, 1.0 - 2**-15

def evaluate(error, kp, time_ps, old, ki):
    global integral
    increment = ki * error
    candidate = integral + increment
    proposed = kp * error + candidate
    if not ((proposed > HIGH and increment > 0) or (proposed < LOW and increment < 0)):
        integral = max(LOW, min(HIGH, candidate))
    return max(LOW, min(HIGH, kp * error + integral))
