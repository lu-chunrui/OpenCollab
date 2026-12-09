from a import read_value


def produce_b(value):
    result = read_value(value)
    return result['reserved']
