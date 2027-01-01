"""Import profiles over HTTP (UC-02): how to read one data source's history files.

GET    /api/v1/import-profiles         every profile
POST   /api/v1/import-profiles         create one (model engineers, administrators)
PUT    /api/v1/import-profiles/{id}    change one
DELETE /api/v1/import-profiles/{id}    remove one
GET    /api/v1/import-profiles/units   the units a conversion can be made from
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from pmp.api.common import not_found
from pmp.api.deps import SignedIn, database_of, signed_in
from pmp.api.problems import ProblemError
from pmp.core import Permission, authorize
from pmp.ingestion import (
    ProfileError,
    ProfileView,
    delete_profile,
    known_units,
    list_profiles,
    save_profile,
)

router = APIRouter(prefix="/api/v1", tags=["ingestion"])
User = Annotated[SignedIn, Depends(signed_in)]


class SettingsIn(BaseModel):
    layout: str | None = Field(default=None, description="long, wide, or null to detect")
    ts_column: str = "ts"
    tag_column: str = "tag"
    value_column: str = "value"
    quality_column: str = "quality"
    delimiter: str = Field(default=",", description="',', ';', tab or '|'")
    decimal: str = Field(default=".", description="'.' or ','")
    ts_format: str | None = Field(default=None, description="strftime; null: ISO 8601")
    timezone: str | None = Field(
        default=None, description="IANA zone of times without an offset; null: offset required"
    )


class ProfileIn(BaseModel):
    name: str
    description: str = ""
    source: str = Field(description="the data source (gateway) the tags are registered under")
    settings: SettingsIn = SettingsIn()
    aliases: dict[str, str] = Field(
        default_factory=dict, description="name in the file -> registry tag name"
    )
    units: dict[str, dict[str, Any]] = Field(
        default_factory=dict,
        description="registry tag name -> {from_unit} or {scale, offset}",
    )


class ProfileOut(ProfileIn):
    id: int
    updated_at: datetime
    updated_by: int | None


def _out(v: ProfileView) -> ProfileOut:
    return ProfileOut(
        id=v.id,
        name=v.name,
        description=v.description,
        source=v.source,
        settings=SettingsIn(**vars(v.settings)),
        aliases=v.aliases,
        units={k: r.as_dict() for k, r in v.units.items()},
        updated_at=v.updated_at,
        updated_by=v.updated_by,
    )


def _problem(error: ProfileError) -> ProblemError:
    if any("does not exist" in p for p in error.problems):
        return not_found("Import profile")
    return ProblemError(
        400,
        "profile_refused",
        "Import profile refused",
        "; ".join(error.problems),
        problems=error.problems,
    )


@router.get("/import-profiles", response_model=list[ProfileOut], summary="Import profiles")
def get_profiles(request: Request, user: User) -> list[ProfileOut]:
    authorize(user.actor, Permission.REGISTRY, what="import profiles")
    with database_of(request).session() as session:
        return [_out(p) for p in list_profiles(session)]


@router.get(
    "/import-profiles/units",
    response_model=list[str],
    summary="Units a file's values can be converted from",
)
def get_units(user: User) -> list[str]:
    return known_units()


def _save(request: Request, user: SignedIn, body: ProfileIn, profile_id: int | None) -> ProfileOut:
    try:
        with database_of(request).session() as session:
            saved = save_profile(
                session,
                user.actor,
                name=body.name,
                description=body.description,
                source=body.source,
                settings=body.settings.model_dump(),
                aliases=body.aliases,
                units=body.units,
                profile_id=profile_id,
                now=datetime.now(UTC),
            )
            return _out(saved)
    except ProfileError as error:
        raise _problem(error) from None


@router.post(
    "/import-profiles",
    status_code=201,
    response_model=ProfileOut,
    summary="Create an import profile (model engineers, administrators)",
)
def post_profile(request: Request, user: User, body: ProfileIn) -> ProfileOut:
    return _save(request, user, body, None)


@router.put(
    "/import-profiles/{profile_id}", response_model=ProfileOut, summary="Change an import profile"
)
def put_profile(request: Request, user: User, profile_id: int, body: ProfileIn) -> ProfileOut:
    return _save(request, user, body, profile_id)


@router.delete("/import-profiles/{profile_id}", status_code=204, summary="Remove an import profile")
def remove_profile(request: Request, user: User, profile_id: int) -> None:
    try:
        with database_of(request).session() as session:
            delete_profile(session, user.actor, profile_id)
    except ProfileError as error:
        raise _problem(error) from None
