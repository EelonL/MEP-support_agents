"""Synthetic IFC builder for tests (small, fully known geometry; no external model needed).

All public methods take coordinates / dimensions in METRES; the builder converts to the
file's project length unit so tests can exercise mm-based and m-based files.
"""

from __future__ import annotations

import numpy as np

import ifcopenshell
import ifcopenshell.api
import ifcopenshell.guid

run = ifcopenshell.api.run


def _frame(direction) -> np.ndarray:
    z = np.asarray(direction, float)
    z = z / np.linalg.norm(z)
    helper = np.array([1.0, 0, 0]) if abs(z[0]) < 0.9 else np.array([0, 1.0, 0])
    x = np.cross(helper, z)
    x /= np.linalg.norm(x)
    y = np.cross(z, x)
    return np.column_stack([x, y, z])


class SyntheticModel:
    def __init__(self, schema: str = "IFC4", unit: str | None = "MILLIMETRE", with_storey: bool = True):
        self.f = run("project.create_file", version=schema)
        if schema == "IFC2X3":
            person = run("owner.add_person", self.f)
            organisation = run("owner.add_organisation", self.f)
            run("owner.add_person_and_organisation", self.f, person=person, organisation=organisation)
            run("owner.add_application", self.f)
        self.project = run("root.create_entity", self.f, ifc_class="IfcProject", name="Synthetic")
        if unit == "MILLIMETRE":
            run("unit.assign_unit", self.f, length={"is_metric": True, "raw": "MILLIMETRE"})
            self.scale = 0.001
        elif unit == "METRE":
            run("unit.assign_unit", self.f, length={"is_metric": True, "raw": "METRE"})
            self.scale = 1.0
        elif unit == "FOOT":
            run("unit.assign_unit", self.f, length={"is_metric": False, "raw": "FEET"})
            self.scale = 0.3048
        else:  # no unit assignment at all
            self.scale = 1.0
        ctx = run("context.add_context", self.f, context_type="Model")
        self.body = run(
            "context.add_context", self.f, context_type="Model", context_identifier="Body",
            target_view="MODEL_VIEW", parent=ctx,
        )
        self.storey = None
        if with_storey:
            site = run("root.create_entity", self.f, ifc_class="IfcSite", name="Site")
            building = run("root.create_entity", self.f, ifc_class="IfcBuilding", name="Building")
            self.storey = run("root.create_entity", self.f, ifc_class="IfcBuildingStorey", name="Level 1")
            self.storey.Elevation = 0.0
            run("aggregate.assign_object", self.f, products=[site], relating_object=self.project)
            run("aggregate.assign_object", self.f, products=[building], relating_object=site)
            run("aggregate.assign_object", self.f, products=[self.storey], relating_object=building)
        self.systems: dict[str, object] = {}

    # -- helpers ---------------------------------------------------------
    def _u(self, metres: float) -> float:
        return metres / self.scale

    def _place(self, product, origin, direction=(0, 0, 1)) -> None:
        m = np.eye(4)
        m[:3, :3] = _frame(direction)
        m[:3, 3] = [self._u(c) for c in origin]
        run("geometry.edit_object_placement", self.f, product=product, matrix=m, is_si=False)

    def _extrude(self, product, profile, length_m: float) -> None:
        rep = run("geometry.add_profile_representation", self.f, context=self.body, profile=profile, depth=length_m)
        run("geometry.assign_representation", self.f, product=product, representation=rep)

    def _finish(self, el, system, in_storey=True) -> None:
        if self.storey is not None and in_storey:
            run("spatial.assign_container", self.f, products=[el], relating_structure=self.storey)
        if system:
            run("system.assign_system", self.f, products=[el], system=self.system(system))

    def _pset(self, el, name: str, lengths_m: dict[str, float]) -> None:
        props = [
            self.f.create_entity(
                "IfcPropertySingleValue",
                Name=k,
                NominalValue=self.f.create_entity("IfcPositiveLengthMeasure", self._u(v)),
            )
            for k, v in lengths_m.items()
        ]
        pset = self.f.create_entity(
            "IfcPropertySet", GlobalId=ifcopenshell.guid.new(), Name=name, HasProperties=props
        )
        self.f.create_entity(
            "IfcRelDefinesByProperties", GlobalId=ifcopenshell.guid.new(), RelatedObjects=[el],
            RelatingPropertyDefinition=pset,
        )

    def system(self, name: str, predefined: str | None = None):
        if name not in self.systems:
            s = run("system.add_system", self.f, ifc_class="IfcDistributionSystem")
            s.Name = name
            if predefined:
                s.PredefinedType = predefined
            self.systems[name] = s
        return self.systems[name]

    # -- elements --------------------------------------------------------
    def pipe(self, name, start, end, diameter=0.1, system=None, nominal=None, ports=False, cls="IfcPipeSegment"):
        start, end = np.asarray(start, float), np.asarray(end, float)
        d = end - start
        el = run("root.create_entity", self.f, ifc_class=cls, name=name)
        profile = self.f.create_entity("IfcCircleProfileDef", ProfileType="AREA", Radius=self._u(diameter / 2))
        self._place(el, start, d)
        self._extrude(el, profile, float(np.linalg.norm(d)))
        if nominal is not None:
            self._pset(el, "Pset_PipeSegmentTypeCommon", {"NominalDiameter": nominal})
        self._finish(el, system)
        if ports:
            return el, self.port(el, start), self.port(el, end)
        return el

    def duct(self, name, start, end, width=0.3, height=0.2, system=None):
        start, end = np.asarray(start, float), np.asarray(end, float)
        d = end - start
        el = run("root.create_entity", self.f, ifc_class="IfcDuctSegment", name=name)
        profile = self.f.create_entity(
            "IfcRectangleProfileDef", ProfileType="AREA", XDim=self._u(width), YDim=self._u(height)
        )
        self._place(el, start, d)
        self._extrude(el, profile, float(np.linalg.norm(d)))
        self._finish(el, system)
        return el

    def tray(self, name, start, end, width=0.3, height=0.1, system=None):
        start, end = np.asarray(start, float), np.asarray(end, float)
        d = end - start
        el = run("root.create_entity", self.f, ifc_class="IfcCableCarrierSegment", name=name)
        profile = self.f.create_entity(
            "IfcRectangleProfileDef", ProfileType="AREA", XDim=self._u(width), YDim=self._u(height)
        )
        self._place(el, start, d)
        self._extrude(el, profile, float(np.linalg.norm(d)))
        self._finish(el, system)
        return el

    def block(self, cls, name, centre, size=0.1, system=None, port_offsets=()):
        """A cube-ish element (fitting / terminal / valve) with optional ports at centre+offset."""
        c = np.asarray(centre, float)
        el = run("root.create_entity", self.f, ifc_class=cls, name=name)
        profile = self.f.create_entity(
            "IfcRectangleProfileDef", ProfileType="AREA", XDim=self._u(size), YDim=self._u(size)
        )
        self._place(el, c - np.array([0, 0, size / 2]), (0, 0, 1))
        self._extrude(el, profile, size)
        self._finish(el, system)
        ports = [self.port(el, c + np.asarray(o, float)) for o in port_offsets]
        return (el, *ports) if ports else el

    def port(self, element, position, direction="NOTDEFINED"):
        p = run("system.add_port", self.f, element=element)
        p.FlowDirection = direction
        self._place(p, position)
        return p

    def connect(self, port_a, port_b):
        run("system.connect_port", self.f, port1=port_a, port2=port_b)

    def relate_elements(self, a, b):
        self.f.create_entity(
            "IfcRelConnectsElements", GlobalId=ifcopenshell.guid.new(), RelatingElement=a, RelatedElement=b
        )

    def structural(self, cls="IfcSlab", name="Slab"):
        el = run("root.create_entity", self.f, ifc_class=cls, name=name)
        if self.storey is not None:
            run("spatial.assign_container", self.f, products=[el], relating_structure=self.storey)
        return el

    def real_pset(self, el, name: str, raw_values: dict[str, float]) -> None:
        """Property set whose values are plain IfcReal (no unit), as written by Revit-style exporters."""
        props = [
            self.f.create_entity(
                "IfcPropertySingleValue", Name=k, NominalValue=self.f.create_entity("IfcReal", float(v))
            )
            for k, v in raw_values.items()
        ]
        pset = self.f.create_entity("IfcPropertySet", GlobalId=ifcopenshell.guid.new(), Name=name, HasProperties=props)
        self.f.create_entity(
            "IfcRelDefinesByProperties", GlobalId=ifcopenshell.guid.new(), RelatedObjects=[el],
            RelatingPropertyDefinition=pset,
        )

    def assign_type(self, el, type_class: str, name: str = "T"):
        t = run("root.create_entity", self.f, ifc_class=type_class, name=name)
        run("type.assign_type", self.f, related_objects=[el], relating_type=t)
        return t

    def mapped_pipe(self, name, start, end, diameter=0.1, map_offset_along_axis=0.0, cls="IfcPipeSegment"):
        """Pipe whose Body is an IfcMappedItem; the mapping target shifts the geometry along the axis."""
        start, end = np.asarray(start, float), np.asarray(end, float)
        d = end - start
        length = float(np.linalg.norm(d))
        el = run("root.create_entity", self.f, ifc_class=cls, name=name)
        profile = self.f.create_entity("IfcCircleProfileDef", ProfileType="AREA", Radius=self._u(diameter / 2))
        src_rep = run("geometry.add_profile_representation", self.f, context=self.body, profile=profile, depth=length)
        origin = self.f.create_entity(
            "IfcAxis2Placement3D", Location=self.f.create_entity("IfcCartesianPoint", (0.0, 0.0, 0.0))
        )
        rmap = self.f.create_entity("IfcRepresentationMap", MappingOrigin=origin, MappedRepresentation=src_rep)
        target = self.f.create_entity(
            "IfcCartesianTransformationOperator3D",
            LocalOrigin=self.f.create_entity("IfcCartesianPoint", (0.0, 0.0, self._u(map_offset_along_axis))),
        )
        item = self.f.create_entity("IfcMappedItem", MappingSource=rmap, MappingTarget=target)
        shape = self.f.create_entity(
            "IfcShapeRepresentation", ContextOfItems=self.body, RepresentationIdentifier="Body",
            RepresentationType="MappedRepresentation", Items=[item],
        )
        el.Representation = self.f.create_entity("IfcProductDefinitionShape", Representations=[shape])
        self._place(el, start, d)
        self._finish(el, None)
        return el

    def save(self, path) -> str:
        self.f.write(str(path))
        return str(path)

    def host_box(self, cls, name, lo, hi):
        """Axis-aligned box element (slab/beam/wall/column) spanning lo..hi (metres)."""
        lo, hi = np.asarray(lo, float), np.asarray(hi, float)
        size = hi - lo
        el = run("root.create_entity", self.f, ifc_class=cls, name=name)
        profile = self.f.create_entity(
            "IfcRectangleProfileDef", ProfileType="AREA", XDim=self._u(size[1]), YDim=self._u(size[0])
        )  # with a +Z extrusion axis the profile X axis maps to world -Y and profile Y to world +X
        self._place(el, [(lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, lo[2]], (0, 0, 1))
        self._extrude(el, profile, float(size[2]))
        if self.storey is not None:
            run("spatial.assign_container", self.f, products=[el], relating_structure=self.storey)
        return el
