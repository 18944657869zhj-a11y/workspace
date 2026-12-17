"""菜谱 AI：流式图 + 同步入口。"""


def __getattr__(name: str):
    if name in {"init_recipe_graph", "recipe_graph", "stream_recipes", "suggest_recipes_sync"}:
        from app.ai.recipe import graph as _graph

        return getattr(_graph, name)
    if name == "RecipeContext":
        from app.ai.recipe.types import RecipeContext

        return RecipeContext
    raise AttributeError(name)


__all__ = [
    "RecipeContext",
    "init_recipe_graph",
    "recipe_graph",
    "stream_recipes",
    "suggest_recipes_sync",
]
