"""项目自定义异常，便于界面与命令行给出清晰、可操作的错误提示。"""


class ConfigValidationError(ValueError):
    """参数配置不合法（数值越界、字段缺失或格式错误）。"""


class TariffValidationError(ConfigValidationError):
    """电价时段表不合法（时间格式错误、时段重叠或覆盖存在空缺）。"""


class DispatchError(RuntimeError):
    """充放电优化或仿真求解失败。"""
