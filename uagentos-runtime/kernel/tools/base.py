"""Tool 统一接口 — 所有 AI 可调用能力的基类

tool_type 分类:
- agent  : 系统内置能力，始终对 AI 可见（BashTool, FileReadTool 等）
- skill  : Skill 注入的领域能力，渐进式披露
- module : Module 提供的能力，Module 启动时可见（memory_search 等）
- mcp    : MCP 外部服务工具，连接后动态可见
"""
from abc import ABC, abstractmethod


class Tool(ABC):

    @property
    @abstractmethod
    def name(self) -> str: ...

    @property
    @abstractmethod
    def description(self) -> str: ...

    @property
    @abstractmethod
    def input_schema(self) -> dict:
        """JSON Schema dict — 传给 LLM API 的参数描述"""
        ...

    @abstractmethod
    async def call(self, *, args: dict, context: dict | None = None) -> str: ...

    @property
    def tool_type(self) -> str:
        return "agent"

    @property
    def is_read_only(self) -> bool:
        return False

    def to_api_schema(self) -> dict:
        return {"type": "function", "function": {
            "name": self.name,
            "description": self.description,
            "parameters": self.input_schema,
        }}
