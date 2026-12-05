"""步數與成本上限：每一步之前檢查，失控時停得下來。

token 數來自模型 API 實際回傳的 usage。本地模型實際花費為 0，
成本以設定的雲端輕量模型單價估算（見 config/settings.py）。
"""

from pydantic import BaseModel


class BudgetExceededError(RuntimeError):
    pass


class BudgetTracker(BaseModel):
    max_steps: int = 8
    max_cost_usd: float = 0.05
    price_input_per_1m: float = 0.15
    price_output_per_1m: float = 0.60
    steps_used: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0

    def check_before_step(self) -> None:
        if self.steps_used >= self.max_steps:
            raise BudgetExceededError(
                f"已達單次任務最大步數上限（{self.steps_used}/{self.max_steps} 步），強制終止。"
            )
        if self.cost_usd >= self.max_cost_usd:
            raise BudgetExceededError(
                f"已達單次任務成本上限（${self.cost_usd:.5f} / ${self.max_cost_usd:.4f}），強制終止。"
            )

    def record_step(self, prompt_tokens: int, completion_tokens: int) -> float:
        self.steps_used += 1
        self.prompt_tokens += prompt_tokens
        self.completion_tokens += completion_tokens
        step_cost = (prompt_tokens * self.price_input_per_1m + completion_tokens * self.price_output_per_1m) / 1_000_000
        self.cost_usd = round(self.cost_usd + step_cost, 8)
        return round(step_cost, 8)
