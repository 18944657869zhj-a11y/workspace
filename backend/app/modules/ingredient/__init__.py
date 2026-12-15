"""食材库数据访问：只读参考数据，进程内单例。"""

from app.modules.ingredient.repository import IngredientRepository, get_default_repo

__all__ = ["IngredientRepository", "get_default_repo"]
