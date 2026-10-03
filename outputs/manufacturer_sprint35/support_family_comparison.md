# Support family comparison - evidence completeness only

No family is ranked. For each criterion: is the manufacturer evidence sufficient to *calculate/determine* it? Sufficient means every mapped field has documented evidence (machine-extracted counts as documented but is flagged).

| criterion | Family A (bracket + rod) | Family B (RapidStrut trapeze + rods) |
|---|---|---|
| applicability (duct type and size) | **INSUFFICIENT** - missing: applicable_duct_size_range | **INSUFFICIENT** - missing: applicable_duct_type, applicable_duct_size_range |
| supported load | sufficient (machine-extracted, unverified) | sufficient (machine-extracted, unverified) |
| support member capacity | sufficient (machine-extracted, unverified) | sufficient (machine-extracted, unverified) |
| component selection (rods, connectors, articles) | **INSUFFICIENT** - missing: compatible_connectors, component_article_numbers, number_of_rods_required | **INSUFFICIENT** - missing: number_of_rods_required |
| capacity of the whole load path (rod, connection) | **INSUFFICIENT** - missing: threaded_rod_load_capacity, connection_capacity | **INSUFFICIENT** - missing: threaded_rod_load_capacity, connection_capacity |
| assembly geometry (dimensions) | **INSUFFICIENT** - missing: component_dimensions | **INSUFFICIENT** - missing: component_dimensions |
| support spacing along the duct | **INSUFFICIENT** - missing: mep_support_spacing | **INSUFFICIENT** - missing: mep_support_spacing |

## Family A - BIS Support Bracket Rectangular Ductwork on M10 rod

* Strength: the only family with a manufacturer statement that it is for rectangular air ducts, and a printed per-bracket allowed load (Type L 490 N, Type Z 230 N).
* Weaknesses: no duct size range, no bracket count per support, no rivet article, no rod capacity, no spacing, bracket dimensions only as an unverified envelope.

## Family B - BIS RapidStrut channel trapeze on M10 rods

* Strength: full channel allowed-load tables as a function of channel span (4 load idealisations, 12 channel types), documented section properties and self-weight, articles for M10 slide nuts, washers and absorption pieces.
* Weaknesses: the documents never say RapidStrut carries rectangular ducts or how a duct is attached; no rod capacity; no slide-nut safe load; no rod count; the older (2018) and newer (2025) editions disagree by ~23%; the manufacturer does not say which load idealisation applies to a duct.

## Conclusion

**Neither family has sufficient manufacturer evidence for a complete, checkable support.** Family B can compute the capacity of the carrying member; Family A can compare a load with a bracket allowed load. Neither can establish rod or connection capacity, and neither documents where supports must be placed along the duct. No complete solution is built here by combining undocumented assumptions.
