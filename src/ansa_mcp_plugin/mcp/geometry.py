"""Bounded, read-only FACE ranking and deletion previews."""

from typing import Annotated, Literal

from mcp.types import CallToolResult
from pydantic import Field

from .schemas import ExpectedModel, ExpectedTarget, ToolResult


OperationId = Annotated[str, Field(min_length=1, max_length=128)]
TTL = Annotated[int, Field(ge=0, le=86400)]
FaceId = Annotated[int, Field(strict=True, ge=1)]
FaceIds = Annotated[list[FaceId], Field(min_length=1, max_length=10000)]
Coordinate = Annotated[float, Field(strict=True, allow_inf_nan=False)]
Point = Annotated[list[Coordinate], Field(min_length=3, max_length=3)]
Limit = Annotated[int, Field(strict=True, ge=1, le=200)]
Deck = Annotated[int, Field(strict=True, ge=0)]
Query = Literal[
    "largest_area",
    "smallest_area",
    "highest_z",
    "lowest_z",
    "nearest_center",
    "normal_pos_z",
    "normal_neg_z",
]


def register(server, submit):
    @server.tool(structured_output=True)
    def ansa_geometry_select(operation_id: OperationId, expected_target: ExpectedTarget,
                             expected_model: ExpectedModel, deck: Deck, query: Query,
                             face_ids: FaceIds | None = None, point: Point | None = None,
                             limit: Limit = 5, ttl_seconds: TTL = 300
                             ) -> Annotated[CallToolResult, ToolResult]:
        """Rank FACE candidates by area, centroid Z, centroid distance, or unit-normal Z.

        This read-only query preserves the model, selection, and visibility. To
        prepare FACE deletion, call ansa_geometry_preview with
        include_delete_conditions=true.
        normal_pos_z sorts unit-normal Z descending and normal_neg_z sorts it
        ascending. Both include all signs and return the unit normal per face.
        Ties use ascending FACE ID.
        Omit face_ids to scan the whole model (up to 10,000 faces). An explicit
        empty list is invalid. nearest_center requires point and measures distance
        to the FACE centroid. Other queries reject point. Values use model units.
        """
        return submit("geometry_select", {"deck": deck, "query": query, "face_ids": face_ids,
                                           "point": point, "limit": limit},
                      operation_id, expected_target, expected_model, ttl_seconds)

    @server.tool(structured_output=True)
    def ansa_geometry_preview(operation_id: OperationId, expected_target: ExpectedTarget,
                              expected_model: ExpectedModel, deck: Deck, query: Query,
                              face_ids: FaceIds | None = None, point: Point | None = None,
                              limit: Limit = 5,
                              include_delete_conditions: Annotated[bool, Field(strict=True)] = False,
                              ttl_seconds: TTL = 300
                              ) -> Annotated[CallToolResult, ToolResult]:
        """Preview FACE deletion by returning ranked candidates, proposed deletion IDs,
        total area, and bounds without changing the model, selection, or visibility.

        Set include_delete_conditions=true to obtain current preconditions for a
        separate ansa_geometry_delete call. With deletion conditions, limit is at most 100.
        normal_pos_z sorts unit-normal Z descending and normal_neg_z sorts it
        ascending. Both include all signs and return the unit normal per face.
        Ties use ascending FACE ID. nearest_center measures distance to the FACE centroid.
        """
        if include_delete_conditions and limit > 100:
            raise ValueError("limit must be at most 100 when include_delete_conditions is true")
        return submit("geometry_preview", {"deck": deck, "query": query, "face_ids": face_ids,
                                            "point": point, "limit": limit,
                                            "include_delete_conditions": include_delete_conditions},
                      operation_id, expected_target, expected_model, ttl_seconds)
