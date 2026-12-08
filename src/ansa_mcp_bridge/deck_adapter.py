"""Native entity and card layouts shared by geometric meshing workflows."""

from dataclasses import dataclass, replace


@dataclass(frozen=True)
class MeshCards:
    node_type: str
    node_id_field: str
    basic_coordinate_fields: tuple
    xyz_fields: tuple
    shell_type: str
    solid_type: str
    shell_id_field: str
    connectivity_prefix: str
    shell_property: str
    solid_property: str
    material_type: str
    density_field: str
    model_write_validated: bool
    node_card_type: str
    perimeter_constraint_fields: tuple
    named_element_shapes: bool = False
    product_of_inertia_sign: int = 1


_NASTRAN = MeshCards(
    node_type="GRID", node_id_field="NID", basic_coordinate_fields=("CP",),
    xyz_fields=("X1", "X2", "X3"), shell_type="SHELL", solid_type="SOLID",
    shell_id_field="EID", connectivity_prefix="G",
    shell_property="PSHELL", solid_property="PSOLID", material_type="MAT1",
    density_field="RHO", model_write_validated=True, node_card_type="GRID",
    perimeter_constraint_fields=("CP", "CD", "PS", "SEID"),
)

_ABAQUS = replace(
    _NASTRAN, node_type="NODE", node_id_field="ID",
    basic_coordinate_fields=("SYSTEM", "TRANSFORM"), xyz_fields=("X", "Y", "Z"),
    shell_id_field="ID", shell_property="SHELL_SECTION", solid_property="SOLID_SECTION",
    material_type="MATERIAL", density_field="DENS", model_write_validated=True, named_element_shapes=True,
    node_card_type="NODE", perimeter_constraint_fields=("SYSTEM", "TRANSFORM"),
    product_of_inertia_sign=-1,
)

_LSDYNA = replace(
    _NASTRAN, node_type="NODE", basic_coordinate_fields=(), xyz_fields=("X", "Y", "Z"),
    shell_type="ELEMENT_SHELL", solid_type="ELEMENT_SOLID", connectivity_prefix="N",
    shell_property="SECTION_SHELL", solid_property="SECTION_SOLID",
    material_type="MAT1 MAT_ELASTIC", density_field="RO", model_write_validated=True, named_element_shapes=True,
    node_card_type="*NODE", perimeter_constraint_fields=("TC", "RC"),
    product_of_inertia_sign=-1,
)

_LAYOUTS = {"NASTRAN": _NASTRAN, "ABAQUS": _ABAQUS, "LSDYNA": _LSDYNA}


def find_mesh_cards(deck, constants):
    """Return the layout for an installed ANSA constant, or None."""
    if type(deck) is not int or deck <= 0:
        return None
    return next((layout for name, layout in _LAYOUTS.items()
                 if getattr(constants, name, None) == deck), None)


def mesh_cards(deck, constants=None):
    """Resolve a deck before interpreting native finite-element cards."""
    if constants is None:
        try:
            from ansa import constants
        except ImportError:
            constants = None
    layout = find_mesh_cards(deck, constants)
    # The standalone ANSA stubs can omit the deck constants.
    if layout is None and type(deck) is int and deck == 1 and type(getattr(constants, "NASTRAN", None)) is not int:
        return _NASTRAN
    if layout is None:
        raise ValueError("this mesh card operation supports " + ", ".join(_LAYOUTS))
    return layout


def is_set_type(kind):
    """Recognize standard SET and the native solver-specific SET families."""
    return kind == "SET" or kind.startswith(("SET_", "SET ", "*SET_"))
