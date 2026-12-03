from pydantic import BaseModel


class BudgetExceededError(RuntimeError):
    pass


class BudgetTracker(BaseModel):
    max_steps: int = 6
    max_cost_usd: float = 0.05
    steps_used: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0

    INPUT_PRICE_PER_1K: float = 0.00015
    OUTPUT_PRICE_PER_1K: float = 0.00060

    def check_before_step(self) -> None:
        if self.steps_used >= self.max_steps:
            raise BudgetExceededError(
                f"已達單次任務最大步數上限 ({self.steps_used}/{self.max_steps} steps)，強制終止迴圈。"
            )
        if self.cost_usd >= self.max_cost_usd:
            raise BudgetExceededError(
                f"已達單次任務成本上限 (${self.cost_usd:.5f}/${self.max_cost_usd:.4f} USD)，強制終止迴圈。"
            )

    def record_step(self, p_tokens: int, c_tokens: int) -> float:
        self.steps_used += 1
        self.prompt_tokens += p_tokens
        self.completion_tokens += c_tokens
        step_cost = (
            (p_tokens / 1000.0) * self.INPUT_PRICE_PER_1K
            + (c_tokens / 1000.0) * self.OUTPUT_PRICE_PER_1K
        )
        self.cost_usd = round(self.cost_usd + step_cost, 6)
        return round(step_cost, 6)
