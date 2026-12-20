class ApiError(Exception):
    def __init__(self, status, code, message, details=None):
        super().__init__(message)
        self.status = status
        self.error = {"code": code, "message": message, "details": details or []}


def invalid(field, message="请检查输入内容"):
    raise ApiError(422, "VALIDATION_ERROR", message, [{"field": field, "message": message}])


def missing():
    raise ApiError(404, "NOT_FOUND", "未找到记录或项目已下架")


def forbidden():
    raise ApiError(403, "FORBIDDEN", "当前账号无权执行此操作")


def integer(data, key, minimum=1, maximum=1_000_000_000):
    value = data.get(key)
    if type(value) is not int or not minimum <= value <= maximum:
        invalid(key, f"{key} 需要填写 {minimum} 至 {maximum} 之间的整数")
    return value


def string(data, key, limit, optional=False):
    value = data.get(key, "")
    if not isinstance(value, str):
        invalid(key)
    value = value.strip()
    if not optional and not value:
        invalid(key, "请填写必填项")
    if len(value) > limit or "\0" in value:
        invalid(key, f"请填写不超过 {limit} 字的有效内容")
    return value
