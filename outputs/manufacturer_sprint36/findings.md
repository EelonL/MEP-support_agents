# Sprint 3.6 findings - Finnish HVAC evidence chain

Case: one real rectangular duct from `NBU_MedicalClinic_Eng-HVAC.ifc` (500 x 400 mm, ~10.5 m, horizontal, IFC degree 4; width/height unit inferred, see `design_case.json`).
No support is placed. The Walraven baseline (Sprint 3.5) is untouched and remains NOT_READY.

**Readiness: NOT_READY.** Three categories block: SPACING, ASSEMBLY, CAPACITY (load-case mapping). Geometry and component identity are sufficient only with proxies and unverified values.

## The nine questions

1. **Current authoritative spacing source for this case?**
   Rakennustieto RT 103447 (chapter 8.1 "Kannatusvälit"), which replaced RT 103428, which in turn replaced RT 84-10818 / LVI 12-10370 (2022). That is established from card metadata only. No ETS NORD document states a spacing for a normal rectangular ventilation duct: the NORDsmoke rules apply to smoke-control ducts only, the NORDduct 3 m (table 3) applies to round spiral ducts, and the NORDrect manual has no spacing statement.

2. **Is the value available to the software?**
   **No.** The content of RT 103447 is paywalled and was not accessed. The only accessible numbers (2.0-2.5 m, Ahonen 2021 and Turunen 2025) are secondary reports of the *superseded* card. They are recorded as `SECONDARY_REPORT_OF_SUPERSEDED` and are not used for placement. SFS-EN 12236 was identified as a strength standard for supports; no spacing number is extracted from it. Nothing was inferred or taken from unofficial sources.

3. **Is the Fischer FUS assembly identifiable?**
   **Only partially.** Documented: FUS 41/2,5 channel (77347), threaded rod (79744), suspension element (576593) and rod-to-channel joint (559763) with article numbers, plus one application caption. **Not documented:** the number of rods per suspended channel, how a duct is attached to or rests on the channel, and which load case represents that. These stay as missing items.

4. **Is channel capacity deterministically checkable?**
   **Yes, with caveats.** The load tables are charts. They were digitised from the vector graphics (gridline-calibrated) and cross-checked against the catalogue recommended loads (within 2%) and against strength/deflection mechanics. `check_fischer_channel` is deterministic, uses the 100 mm grid without interpolation, and covers the channel only (not rod, nut or anchor). The numbers are digitised, not manufacturer-published, and MACHINE_EXTRACTED. A catalogue/web-page edition conflict (Iy 6.0 vs 6.44 cm4, mass 2.45 vs 2.53 kg/m) is recorded unresolved; neither is declared current.

5. **Is the load case mappable?**
   **No.** The three load cases are defined (central point, two point loads, uniform; per-point vs total meaning established). Fischer does not state which one applies to a duct on a suspended channel. An explicit experimental conservative mapping (LC1) exists, labelled as the researcher's mechanics argument, never manufacturer data. Unmapped or unknown load cases are REJECTED by the capacity check.

6. **Manufacturer CAD obtained?**
   **No.** Fischer's CAD portal is interactive and was not downloaded (no access-control bypass). Geometry falls back to simplified proxies. For the suspension and joint articles no documented dimensions exist, so no geometry is produced for them. The CAD provenance record and CAD-vs-datasheet comparison are implemented and tested on synthetic data only.

7. **Fischer <-> Dahl/LVI cross-reference?**
   **Confirmed from documents** for three pairs: LVI 3219073 <-> Fischer 77347 (FUS 41/2,5 - 3 m), 3285162 <-> 559763, 3219081 <-> 92295. The Dahl identity is `DISTRIBUTOR_CATALOG` authority: identity only, never capacity, geometry or load case. Cross-references remain MACHINE_EXTRACTED.

8. **Values still needing human verification** (queue: `verification_queue.json`, 89 items, ordered by engineering importance, none auto-verified):
   spacing (RT 103447 content, the secondary values) -> Fischer channel capacity curves -> load-case interpretation (and a manufacturer statement for the mapping) -> product identity/cross-references -> channel dimensions -> rod compatibility.

9. **Readiness classification: NOT_READY.**
   Blockers: SPACING (no current accessible rule), ASSEMBLY (rods per support and duct attachment undocumented), CAPACITY (load case mapping unknown). Anchor capacity is not required by the gate; a later sprint may end supports only at GEOMETRIC_HOST_CANDIDATEs and must not claim an ENGINEERED_FIXING_HOST.

## Other notes
- The duct mass in the design case comes from a Walraven weight table (EXACT 400x500, 16.2 kg/m non-insulated, 22.4 insulated); insulation is not stated in the IFC. This is a different manufacturer's duct data and is shown with its own provenance.
- The design case is not a code-compliant design and makes no such claim.
