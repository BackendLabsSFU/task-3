from collections import defaultdict
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from api.recipes import AllergenShort, CuisineShort, RecipeIngredientRead
from config import settings
from models import (
    Allergen,
    Cuisine,
    Ingredient,
    Recipe,
    RecipeIngredient,
    db_helper,
    recipe_allergens,
)

router = APIRouter(
    tags=["Ingredients"],
    prefix=settings.url.ingredients,
)

RECIPE_BASE_FIELDS = ("id", "name", "difficulty", "description", "cooking_time")
ALLOWED_INCLUDE = {"cuisine", "ingredients", "allergens"}


class IngredientCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class IngredientUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class IngredientRead(BaseModel):
    id: int
    name: str


async def get_ingredient_or_404(
    session: AsyncSession, ingredient_id: int
) -> Ingredient:
    ingredient = await session.get(Ingredient, ingredient_id)
    if ingredient is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Ingredient with id {ingredient_id} not found",
        )
    return ingredient


def parse_csv_param(value: str | None) -> list[str]:
    if value is None or value.strip() == "":
        return []
    return [part.strip() for part in value.split(",") if part.strip()]


def validate_include_and_select(
    include: str | None,
    select_fields: str | None,
) -> tuple[set[str], list[str]]:
    include_values = parse_csv_param(include)
    unknown_include = [
        item for item in include_values if item not in ALLOWED_INCLUDE
    ]
    if unknown_include:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported include values: {unknown_include}",
        )

    selected_fields = parse_csv_param(select_fields)
    if not selected_fields:
        selected_fields = list(RECIPE_BASE_FIELDS)
    unknown_select = [
        field for field in selected_fields if field not in RECIPE_BASE_FIELDS
    ]
    if unknown_select:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported select values: {unknown_select}",
        )
    return set(include_values), selected_fields


async def build_ingredient_recipes(
    session: AsyncSession,
    recipes: list[Recipe],
    include_values: set[str],
    selected_fields: list[str],
) -> list[dict[str, Any]]:
    if not recipes:
        return []

    recipe_ids = [recipe.id for recipe in recipes]
    cuisines_by_id: dict[int, Cuisine] = {}
    allergens_by_recipe: dict[int, list[Allergen]] = defaultdict(list)
    ingredients_by_recipe: dict[int, list[RecipeIngredientRead]] = defaultdict(list)

    if "cuisine" in include_values:
        cuisine_ids = {recipe.cuisine_id for recipe in recipes}
        cuisines = (
            await session.scalars(select(Cuisine).where(Cuisine.id.in_(cuisine_ids)))
        ).all()
        cuisines_by_id = {cuisine.id: cuisine for cuisine in cuisines}

    if "allergens" in include_values:
        allergen_rows = (
            await session.execute(
                select(recipe_allergens.c.recipe_id, Allergen)
                .join(Allergen, Allergen.id == recipe_allergens.c.allergen_id)
                .where(recipe_allergens.c.recipe_id.in_(recipe_ids))
                .order_by(Allergen.id)
            )
        ).all()
        for recipe_id, allergen in allergen_rows:
            allergens_by_recipe[recipe_id].append(allergen)

    if "ingredients" in include_values:
        ingredient_rows = (
            await session.execute(
                select(RecipeIngredient, Ingredient)
                .join(Ingredient, Ingredient.id == RecipeIngredient.ingredient_id)
                .where(RecipeIngredient.recipe_id.in_(recipe_ids))
                .order_by(RecipeIngredient.id)
            )
        ).all()
        for recipe_ingredient, ingredient in ingredient_rows:
            ingredients_by_recipe[recipe_ingredient.recipe_id].append(
                RecipeIngredientRead(
                    id=ingredient.id,
                    quantity=recipe_ingredient.quantity,
                    measurement=int(recipe_ingredient.measurement),
                    name=ingredient.name,
                )
            )

    result: list[dict[str, Any]] = []
    for recipe in recipes:
        item = {field: getattr(recipe, field) for field in selected_fields}
        if "cuisine" in include_values:
            item["cuisine"] = CuisineShort.model_validate(
                cuisines_by_id[recipe.cuisine_id]
            ).model_dump()
        if "allergens" in include_values:
            item["allergens"] = [
                AllergenShort.model_validate(allergen).model_dump()
                for allergen in allergens_by_recipe[recipe.id]
            ]
        if "ingredients" in include_values:
            item["ingredients"] = [
                recipe_ingredient.model_dump()
                for recipe_ingredient in ingredients_by_recipe[recipe.id]
            ]
        result.append(item)
    return result


@router.get("", response_model=list[IngredientRead])
async def list_ingredients(
    session: Annotated[AsyncSession, Depends(db_helper.session_getter)],
):
    stmt = select(Ingredient).order_by(Ingredient.id)
    ingredients = await session.scalars(stmt)
    return ingredients.all()


@router.post("", response_model=IngredientRead, status_code=status.HTTP_201_CREATED)
async def create_ingredient(
    session: Annotated[AsyncSession, Depends(db_helper.session_getter)],
    ingredient_create: IngredientCreate,
):
    ingredient = Ingredient(name=ingredient_create.name)
    session.add(ingredient)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Ingredient with name '{ingredient_create.name}' already exists",
        )
    await session.refresh(ingredient)
    return ingredient


@router.get("/{id}/recipes")
async def list_ingredient_recipes(
    session: Annotated[AsyncSession, Depends(db_helper.session_getter)],
    id: int,
    include: Annotated[str | None, Query()] = None,
    select_fields: Annotated[str | None, Query(alias="select")] = None,
):
    await get_ingredient_or_404(session, id)
    include_values, selected_fields = validate_include_and_select(
        include,
        select_fields,
    )
    stmt = (
        select(Recipe)
        .join(RecipeIngredient, RecipeIngredient.recipe_id == Recipe.id)
        .where(RecipeIngredient.ingredient_id == id)
        .order_by(Recipe.id)
        .distinct()
    )
    recipes = await session.scalars(stmt)
    return await build_ingredient_recipes(
        session,
        list(recipes.all()),
        include_values,
        selected_fields,
    )


@router.get("/{id}", response_model=IngredientRead)
async def get_ingredient(
    session: Annotated[AsyncSession, Depends(db_helper.session_getter)],
    id: int,
):
    return await get_ingredient_or_404(session, id)


@router.put("/{id}", response_model=IngredientRead)
async def update_ingredient(
    session: Annotated[AsyncSession, Depends(db_helper.session_getter)],
    id: int,
    ingredient_update: IngredientUpdate,
):
    ingredient = await get_ingredient_or_404(session, id)
    ingredient.name = ingredient_update.name
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Ingredient with name '{ingredient_update.name}' already exists",
        )
    await session.refresh(ingredient)
    return ingredient


@router.delete("/{id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_ingredient(
    session: Annotated[AsyncSession, Depends(db_helper.session_getter)],
    id: int,
):
    ingredient = await get_ingredient_or_404(session, id)
    try:
        await session.delete(ingredient)
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Ingredient with id {id} is used by recipes",
        )
