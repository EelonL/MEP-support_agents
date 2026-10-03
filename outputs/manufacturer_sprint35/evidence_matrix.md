# Evidence matrix - rectangular HVAC duct support (Walraven)

Status vocabulary: DOCUMENTED_VERIFIED / DOCUMENTED_MACHINE_EXTRACTED / DOCUMENTED_UNVERIFIED / NOT_DOCUMENTED / NOT_REQUIRED_FOR_CURRENT_SCOPE.
Nothing is DOCUMENTED_VERIFIED until a person records a decision in the verification log.

Documents searched: walraven-bis-ventilation-brochure-int, walraven-duct-dimensions-weights-en-2019, walraven-f0515-bracket-rect-ductwork-en-uk, walraven-me-catalogue-2019, walraven-rapidstrut-datasheet-en-2018, walraven-rapidstrut-datasheet-int-2025

| field | Family A | Family B |
|---|---|---|
| applicable_duct_type | MACHINE_EXTRACTED | **NOT_DOCUMENTED** |
| applicable_duct_size_range | **NOT_DOCUMENTED** | **NOT_DOCUMENTED** |
| duct_mass_or_supported_load | MACHINE_EXTRACTED | MACHINE_EXTRACTED |
| mep_support_spacing | **NOT_DOCUMENTED** | **NOT_DOCUMENTED** |
| support_member_capacity | MACHINE_EXTRACTED | MACHINE_EXTRACTED |
| threaded_rod_compatibility | MACHINE_EXTRACTED | MACHINE_EXTRACTED |
| threaded_rod_load_capacity | **NOT_DOCUMENTED** | **NOT_DOCUMENTED** |
| number_of_rods_required | **NOT_DOCUMENTED** | **NOT_DOCUMENTED** |
| rail_or_bracket_capacity | MACHINE_EXTRACTED | MACHINE_EXTRACTED |
| rail_allowable_span | not required (scope) | MACHINE_EXTRACTED |
| compatible_connectors | **NOT_DOCUMENTED** | MACHINE_EXTRACTED |
| connection_capacity | **NOT_DOCUMENTED** | **NOT_DOCUMENTED** |
| structural_fixing_anchor_compatibility | not required (scope) | not required (scope) |
| component_dimensions | **NOT_DOCUMENTED** | **NOT_DOCUMENTED** |
| component_article_numbers | **NOT_DOCUMENTED** | MACHINE_EXTRACTED |

## A: BIS Support Bracket Rectangular Ductwork on M10 threaded rod

Components: 4125001, 4125003, 6303010, 6303210, UNRESOLVED: pop rivet (no article documented)

### applicable_duct_type - DOCUMENTED_MACHINE_EXTRACTED
Datasheet states 'for fixing of rectangular air ducts' (round ducts have a separate bracket family).
- cite: 4125001 applicability = for fixing of rectangular air ducts [MACHINE_EXTRACTED] (BIS Support Bracket Rectangular Ductwork (F 05 15), p.1, Features and benefits)
- cite: 4125003 applicability = for fixing of rectangular air ducts [MACHINE_EXTRACTED] (BIS Support Bracket Rectangular Ductwork (F 05 15), p.1, Features and benefits)

### applicable_duct_size_range - NOT_DOCUMENTED
No permitted duct width/height range is printed for the brackets.
- gap: duct width/height limits
- gap: duct mass limit other than the bracket Fa,z
- searched (negative finding): 6 acquired documents

### duct_mass_or_supported_load - DOCUMENTED_MACHINE_EXTRACTED
Tabulated duct mass (kg/m) by B x H for insulated and non-insulated ducts; sizes not in the table (e.g. 300 x 300) have no value.
- cite: walraven.duct_mass.non_insulated (325 cells, 200-3150 mm, H>=B) = table [MACHINE_EXTRACTED] (Air Duct Dimensions and Weights (data sheet), p.2, Air Duct: non-insulated - Declaration of weight in kg/m)
- cite: walraven.duct_mass.insulated (325 cells, 200-3150 mm, H>=B) = table [MACHINE_EXTRACTED] (Air Duct Dimensions and Weights (data sheet), p.3, Air Duct: insulated - Declaration of weight in kg/m)
- gap: sizes between tabulated sizes (no interpolation)
- gap: insulation state of the actual duct

### mep_support_spacing - NOT_DOCUMENTED
No manufacturer rule for the distance between consecutive duct supports was found. Rail span tables exist but are SUPPORT_MEMBER_SPAN evidence and are excluded: walraven.support_member_capacity.rapidstrut.central_point_load, walraven.support_member_capacity.rapidstrut.two_equal_loads, walraven.support_member_capacity.rapidstrut.three_equal_loads, walraven.support_member_capacity.rapidstrut.uniformly_distributed_load, walraven.support_member_capacity.rapidstrut.edition_conflict
- gap: supports cannot be positioned along the duct from manufacturer evidence; tributary length must be an explicit experimental input or come from an external standard (not activated)
- searched (negative finding): 6 acquired documents

### support_member_capacity - DOCUMENTED_MACHINE_EXTRACTED
Maximum allowed load Fa,z per bracket (L 490 N, Z 230 N); load case, safety factor and test basis are not defined.
- cite: 4125001 Fa,z = 490.0 N [MACHINE_EXTRACTED] (BIS Support Bracket Rectangular Ductwork (F 05 15), p.1, Part No. / Type / R / Fa,z (N) / Pack)
- cite: 4125003 Fa,z = 230.0 N [MACHINE_EXTRACTED] (BIS Support Bracket Rectangular Ductwork (F 05 15), p.1, Part No. / Type / R / Fa,z (N) / Pack)

### threaded_rod_compatibility - DOCUMENTED_MACHINE_EXTRACTED
Compatibility is inferred from matching thread designations (bracket R = M10, rod M10); no document states the combination as a system.
- cite: 4125001 -> 6303010 = M10 suspension rod for bracket [MACHINE_EXTRACTED] (Walraven Fixings for Ventilation Systems (brochure), p.17, BIS Threaded Rods)
- cite: 4125001 -> 6303210 = M10 suspension rod for bracket [MACHINE_EXTRACTED] (Walraven Fixings for Ventilation Systems (brochure), p.17, BIS Threaded Rods)
- cite: 4125003 -> 6303010 = M10 suspension rod for bracket [MACHINE_EXTRACTED] (Walraven Fixings for Ventilation Systems (brochure), p.17, BIS Threaded Rods)
- cite: 4125003 -> 6303210 = M10 suspension rod for bracket [MACHINE_EXTRACTED] (Walraven Fixings for Ventilation Systems (brochure), p.17, BIS Threaded Rods)
- gap: explicit manufacturer statement of the combination

### threaded_rod_load_capacity - NOT_DOCUMENTED
No load capacity is printed for the M10 threaded rods; only thread size, DIN 976-1 and steel strength class 4.8 are stated. A capacity derived from the class would be an external-standard value.
- gap: rod tensile capacity (manufacturer)
- searched (negative finding): 6 acquired documents

### number_of_rods_required - NOT_DOCUMENTED
Neither the number of brackets per support nor the number of rods is documented.
- gap: brackets per support
- gap: rods per support
- searched (negative finding): 6 acquired documents

### rail_or_bracket_capacity - DOCUMENTED_MACHINE_EXTRACTED
Bracket allowed load (same evidence as support_member_capacity).
- cite: 4125001 Fa,z = 490.0 N [MACHINE_EXTRACTED] (BIS Support Bracket Rectangular Ductwork (F 05 15), p.1, Part No. / Type / R / Fa,z (N) / Pack)
- cite: 4125003 Fa,z = 230.0 N [MACHINE_EXTRACTED] (BIS Support Bracket Rectangular Ductwork (F 05 15), p.1, Part No. / Type / R / Fa,z (N) / Pack)

### rail_allowable_span - NOT_REQUIRED_FOR_CURRENT_SCOPE
This family has no rail, so there is no SUPPORT_MEMBER_SPAN.

### compatible_connectors - NOT_DOCUMENTED
Bracket-to-duct uses pop rivets (hole 4.5 mm is documented) but no rivet article or count is documented.
- cite: pop-rivet hole = 4.5 mm [MACHINE_EXTRACTED] (BIS Support Bracket Rectangular Ductwork (F 05 15), p.1, Features and benefits)
- gap: REQUIRED: pop-rivet article
- gap: rivet count
- searched (negative finding): 6 acquired documents

### connection_capacity - NOT_DOCUMENTED
No safe load for the rivet connection to the duct wall is documented.
- gap: rivet shear/pull-out capacity
- searched (negative finding): 6 acquired documents

### structural_fixing_anchor_compatibility - NOT_REQUIRED_FOR_CURRENT_SCOPE
Outside the research scope (scope ends at the top of the rod). The catalogue lists anchors and points to manufacturer calculation software, but no anchor-to-rod compatibility or capacity is documented here; see ENGINEERED_FIXING_HOST.

### component_dimensions - NOT_DOCUMENTED
Bracket: overall envelope only, from a secondary source (unverified); rod: diameter from the M10 designation.
- cite: 4125001.geometry.height = 100.0 mm [UNKNOWN] (Walraven Support Bracket Rectangular Ductwork - product page)
- cite: 4125001.geometry.width = 30.0 mm [UNKNOWN] (Walraven Support Bracket Rectangular Ductwork - product page)
- cite: 4125001.geometry.depth = 40.0 mm [UNKNOWN] (Walraven Support Bracket Rectangular Ductwork - product page)
- cite: 4125003.geometry.height = 63.0 mm [UNKNOWN] (Walraven Support Bracket Rectangular Ductwork - product page)
- cite: 4125003.geometry.width = 30.0 mm [UNKNOWN] (Walraven Support Bracket Rectangular Ductwork - product page)
- cite: 4125003.geometry.depth = 76.0 mm [UNKNOWN] (Walraven Support Bracket Rectangular Ductwork - product page)
- ... 2 more citations in evidence_matrix.json
- gap: REQUIRED: bracket body/profile dimensions
- gap: REQUIRED: pop-rivet dimensions

### component_article_numbers - NOT_DOCUMENTED
Brackets 4125001/4125003 and M10 rods are identified; the pop rivet has no article.
- cite: article 4125001 = BIS Support Bracket Rectangular Ductwork Type L [MACHINE_EXTRACTED] (BIS Support Bracket Rectangular Ductwork (F 05 15), p.1, Part No. / Type / R / Fa,z (N) / Pack)
- cite: article 4125003 = BIS Support Bracket Rectangular Ductwork Type Z [MACHINE_EXTRACTED] (BIS Support Bracket Rectangular Ductwork (F 05 15), p.1, Part No. / Type / R / Fa,z (N) / Pack)
- cite: article 6303010 = BIS Threaded Rod M10 1 m [MACHINE_EXTRACTED] (Walraven Fixings for Ventilation Systems (brochure), p.17, BIS Threaded Rods)
- cite: article 6303210 = BIS Threaded Rod M10 2 m [MACHINE_EXTRACTED] (Walraven Fixings for Ventilation Systems (brochure), p.17, BIS Threaded Rods)
- gap: REQUIRED: pop-rivet article


## B: BIS RapidStrut channel trapeze on M10 threaded rods

Components: 6505224, 6505225, 6505242, 6505244, 6505245, 6505324, 6505325, 6505342, 6505344, 6505345, 6505365, 6505385, 6505624, 6505625, 6505644, 6505645, 6505665, 6505685, 6303010, 6303210, 665185110, 6517010, 66588010, 4125006

### applicable_duct_type - NOT_DOCUMENTED
The RapidStrut data sheet describes a universal channel (example load: hanging pipes); it makes no statement about supporting rectangular ducts. (The BIS Aero Rail is 'especially designed for support of air ducts' but has no load data.)
- gap: statement that RapidStrut channels carry rectangular ducts
- gap: duct-to-channel attachment
- searched (negative finding): 6 acquired documents

### applicable_duct_size_range - NOT_DOCUMENTED
No duct size range (the channel capacity is independent of duct size and given only as load vs span).
- searched (negative finding): 6 acquired documents

### duct_mass_or_supported_load - DOCUMENTED_MACHINE_EXTRACTED
Same documented duct mass table as family A.
- cite: walraven.duct_mass.non_insulated (325 cells, 200-3150 mm, H>=B) = table [MACHINE_EXTRACTED] (Air Duct Dimensions and Weights (data sheet), p.2, Air Duct: non-insulated - Declaration of weight in kg/m)
- cite: walraven.duct_mass.insulated (325 cells, 200-3150 mm, H>=B) = table [MACHINE_EXTRACTED] (Air Duct Dimensions and Weights (data sheet), p.3, Air Duct: insulated - Declaration of weight in kg/m)

### mep_support_spacing - NOT_DOCUMENTED
No manufacturer rule for the distance between consecutive duct supports was found. Rail span tables exist but are SUPPORT_MEMBER_SPAN evidence and are excluded: walraven.support_member_capacity.rapidstrut.central_point_load, walraven.support_member_capacity.rapidstrut.two_equal_loads, walraven.support_member_capacity.rapidstrut.three_equal_loads, walraven.support_member_capacity.rapidstrut.uniformly_distributed_load, walraven.support_member_capacity.rapidstrut.edition_conflict
- gap: supports cannot be positioned along the duct from manufacturer evidence; tributary length must be an explicit experimental input or come from an external standard (not activated)
- searched (negative finding): 6 acquired documents

### support_member_capacity - DOCUMENTED_MACHINE_EXTRACTED
Allowed channel load by span for 4 load idealisations and 12 channel types (L/200 deflection, overall safety factor 1.54). Valid for the channel only. Editions 12/2018 and 2025 disagree by ~23%.
- cite: CENTRAL_POINT_LOAD (360 cells) = load table [MACHINE_EXTRACTED] (Walraven RapidStrut Channels - Technical Data Sheet (INT), p.4, Fixing channel: suspension on 1 point)
- cite: TWO_EQUAL_LOADS (360 cells) = load table [MACHINE_EXTRACTED] (Walraven RapidStrut Channels - Technical Data Sheet (INT), p.5, Fixing channel: 2 equal loads)
- cite: THREE_EQUAL_LOADS (360 cells) = load table [MACHINE_EXTRACTED] (Walraven RapidStrut Channels - Technical Data Sheet (INT), p.6, Fixing channel: 3 equal loads)
- cite: UNIFORMLY_DISTRIBUTED_LOAD (360 cells) = load table [MACHINE_EXTRACTED] (Walraven RapidStrut Channels - Technical Data Sheet (INT), p.7, Fixing channel: uniformly distributed load)
- gap: which load idealisation represents a duct on a trapeze (manufacturer does not say)
- gap: torsion measures for flanks >= 62 mm are mentioned, not quantified
- gap: EDITION CONFLICT: 2018 vs 2025 tables differ (rule walraven.support_member_capacity.rapidstrut.edition_conflict)

### threaded_rod_compatibility - DOCUMENTED_MACHINE_EXTRACTED
Rubber absorption piece is documented for rails in combination with M10 threaded rod; M10 slide nuts exist (thread designation).
- cite: 4125006 documented use = noise insulating suspension of fixing rail in combination with threaded rod M10; suitable for RapidStrut rails and RapidRail profiles [MACHINE_EXTRACTED] (Walraven Mechanical and Electrical catalogue, p.40, BIS Rubber Absorption Piece)
- cite: 665185110 thread = M10 [MACHINE_EXTRACTED] (Walraven Mechanical and Electrical catalogue, p.55, BIS RapidStrut Slide Nut G2 (BUP1000))
- cite: 6517010 thread = M10 [MACHINE_EXTRACTED] (Walraven Mechanical and Electrical catalogue, p.55, BIS Strut Slide Nut (zp))

### threaded_rod_load_capacity - NOT_DOCUMENTED
No load capacity is printed for the M10 threaded rods; only thread size, DIN 976-1 and steel strength class 4.8 are stated. A capacity derived from the class would be an external-standard value.
- gap: rod tensile capacity (manufacturer)
- searched (negative finding): 6 acquired documents

### number_of_rods_required - NOT_DOCUMENTED
Not documented. (Tables assume a free-bending support at each end; how many rods a trapeze needs is not stated.)
- gap: rods per trapeze
- searched (negative finding): 6 acquired documents

### rail_or_bracket_capacity - DOCUMENTED_MACHINE_EXTRACTED
Channel allowed load vs span (same evidence as support_member_capacity).
- cite: CENTRAL_POINT_LOAD (360 cells) = load table [MACHINE_EXTRACTED] (Walraven RapidStrut Channels - Technical Data Sheet (INT), p.4, Fixing channel: suspension on 1 point)
- cite: TWO_EQUAL_LOADS (360 cells) = load table [MACHINE_EXTRACTED] (Walraven RapidStrut Channels - Technical Data Sheet (INT), p.5, Fixing channel: 2 equal loads)
- cite: THREE_EQUAL_LOADS (360 cells) = load table [MACHINE_EXTRACTED] (Walraven RapidStrut Channels - Technical Data Sheet (INT), p.6, Fixing channel: 3 equal loads)
- cite: UNIFORMLY_DISTRIBUTED_LOAD (360 cells) = load table [MACHINE_EXTRACTED] (Walraven RapidStrut Channels - Technical Data Sheet (INT), p.7, Fixing channel: uniformly distributed load)

### rail_allowable_span - DOCUMENTED_MACHINE_EXTRACTED
The tables give allowed LOAD at each channel SPAN (SUPPORT_MEMBER_SPAN, 200-6000 mm); they define no maximum span as such and are not duct support spacing.
- cite: CENTRAL_POINT_LOAD (360 cells) = load table [MACHINE_EXTRACTED] (Walraven RapidStrut Channels - Technical Data Sheet (INT), p.4, Fixing channel: suspension on 1 point)
- cite: TWO_EQUAL_LOADS (360 cells) = load table [MACHINE_EXTRACTED] (Walraven RapidStrut Channels - Technical Data Sheet (INT), p.5, Fixing channel: 2 equal loads)
- cite: THREE_EQUAL_LOADS (360 cells) = load table [MACHINE_EXTRACTED] (Walraven RapidStrut Channels - Technical Data Sheet (INT), p.6, Fixing channel: 3 equal loads)
- cite: UNIFORMLY_DISTRIBUTED_LOAD (360 cells) = load table [MACHINE_EXTRACTED] (Walraven RapidStrut Channels - Technical Data Sheet (INT), p.7, Fixing channel: uniformly distributed load)

### compatible_connectors - DOCUMENTED_MACHINE_EXTRACTED
Slide nut M10, U-shaped washer and rubber absorption piece articles; rail connectors (for splicing) are not needed for a single-span trapeze.
- cite: 665185110 = BIS RapidStrut Slide Nut G2 M10 [MACHINE_EXTRACTED] (Walraven Mechanical and Electrical catalogue, p.55, BIS RapidStrut Slide Nut G2 (BUP1000))
- cite: 6517010 = BIS Strut Slide Nut (zp) M10 [MACHINE_EXTRACTED] (Walraven Mechanical and Electrical catalogue, p.55, BIS Strut Slide Nut (zp))
- cite: 66588010 = BIS Strut Washer - U-shaped (BUP1000) d1 11.0 mm [MACHINE_EXTRACTED] (Walraven Mechanical and Electrical catalogue, p.58, BIS Strut Washer - U-shaped)
- cite: 4125006 = BIS Rubber Absorption Piece M + F [MACHINE_EXTRACTED] (Walraven Mechanical and Electrical catalogue, p.40, BIS Rubber Absorption Piece)
- gap: explicit statement of the rod-through-channel arrangement

### connection_capacity - NOT_DOCUMENTED
The data sheet says the load must not exceed the safe load of the slide nut, but no slide-nut value is printed in any acquired document.
- gap: slide nut safe load (M10)
- searched (negative finding): 6 acquired documents

### structural_fixing_anchor_compatibility - NOT_REQUIRED_FOR_CURRENT_SCOPE
Outside the research scope (scope ends at the top of the rod). The data sheet explicitly excludes anchoring strength from the channel tables.

### component_dimensions - NOT_DOCUMENTED
Channel overall section B x H x s is documented; slide nut, U washer and absorption piece have no printed dimensions; the C-profile lip/flange geometry is not documented in text.
- cite: 6505224.geometry.section = 41.0 mm [MACHINE_EXTRACTED] (Walraven Fixings for Ventilation Systems (brochure), p.10, BIS RapidStrut Fixing Rail (pg))
- cite: 6303010.geometry.rod_diameter = 10.0 mm [MACHINE_EXTRACTED] (Walraven Fixings for Ventilation Systems (brochure), p.17, BIS Threaded Rods)
- gap: REQUIRED: slide nut dimensions
- gap: REQUIRED: washer outline
- gap: channel lip/flange geometry

### component_article_numbers - DOCUMENTED_MACHINE_EXTRACTED
Channels, M10 rods, M10 slide nut and U-washer articles are identified.
- cite: article 6505224 = BIS RapidStrut Fixing Rail 41x21x1.5 2 m [MACHINE_EXTRACTED] (Walraven Fixings for Ventilation Systems (brochure), p.10, BIS RapidStrut Fixing Rail (pg))
- cite: article 6505225 = BIS RapidStrut Fixing Rail 41x21x2.5 2 m [MACHINE_EXTRACTED] (Walraven Fixings for Ventilation Systems (brochure), p.10, BIS RapidStrut Fixing Rail (pg))
- cite: article 6505242 = BIS RapidStrut Fixing Rail 41x41x2 2 m [MACHINE_EXTRACTED] (Walraven Fixings for Ventilation Systems (brochure), p.10, BIS RapidStrut Fixing Rail (pg))
- cite: article 6303010 = BIS Threaded Rod M10 1 m [MACHINE_EXTRACTED] (Walraven Fixings for Ventilation Systems (brochure), p.17, BIS Threaded Rods)
- cite: article 6303210 = BIS Threaded Rod M10 2 m [MACHINE_EXTRACTED] (Walraven Fixings for Ventilation Systems (brochure), p.17, BIS Threaded Rods)
- cite: article 665185110 = BIS RapidStrut Slide Nut G2 M10 [MACHINE_EXTRACTED] (Walraven Mechanical and Electrical catalogue, p.55, BIS RapidStrut Slide Nut G2 (BUP1000))
- ... 1 more citations in evidence_matrix.json
