from abc import ABC, abstractmethod
from typing import Any
import os


class Module(ABC):
    """Module 基类。所有系统级后端服务继承此类。
    
    Module 是 AI 不可见的后端服务，通过事件与系统交互。
    Module 可通过 get_tools() 向 AI 暴露 Tool 接口。
    """
    
    def __init__(self, config: dict | None = None, module_dir: str | None = None):
        self.config = config or {}
        self.kernel = None
        self.module_dir = module_dir
        self._running = False

    @property
    @abstractmethod
    def id(self) -> str:
        """Module 唯一标识"""
        pass

    def get_resource(self, filename: str) -> str:
        """获取 Module 目录下的资源文件路径"""
        if self.module_dir:
            return os.path.join(self.module_dir, filename)
        return filename

    def initialize(self, kernel: Any) -> None:
        """初始化，接收 kernel 引用"""
        self.kernel = kernel

    def start(self) -> None:
        """启动 Module"""
        self._running = True

    def stop(self) -> None:
        """停止 Module"""
        self._running = False

    def shutdown(self) -> None:
        """资源清理（兼容旧接口，内部调用 stop）"""
        self.stop()

    def register_hooks(self, event_bus: Any) -> None:
        """注册 Hook 到 EventBus（可选）"""
        pass

    def get_capability_prompt(self) -> str | None:
        """返回该 Module 提供的能力说明（用于拼接到 System Prompt）"""
        return None

    def get_tools(self) -> list:
        """返回此 Module 提供的 Tool 实例列表"""
        return []
