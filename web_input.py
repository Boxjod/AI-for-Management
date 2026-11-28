from flask import request


def body():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ValueError('请提交 JSON 对象')
    return data


def string(data, key, minimum=0, maximum=6000):
    value = data.get(key, '')
    if not isinstance(value, str) or not minimum <= len(value.strip()) <= maximum:
        raise ValueError(f'{key} 需要 {minimum}–{maximum} 个字符')
    return value.strip()


def integer(value, label, minimum=0, maximum=10**12):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f'{label} 必须为 {minimum:,}–{maximum:,} 的整数')
    return value
