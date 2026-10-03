# Medical Clinic IFC sources

IFC files are git-ignored. Retrieval date for everything below: **2026-10-02**.

## Provenance of the archive

- Archive: `NBU_MedicalClinic_ifc.zip` (82,736,494 bytes, Last-Modified 2015-10-05 per HTTP header)
- URL: https://tib.eu/data/duraark/BuildingData/01_IFC/NBU_MedicalClinic_ifc.zip
- Host: TIB / DURAARK data repository (http://duraark.eu/data-repository/), which redistributes the
  National BIM Standard-United States (NBIMS-US) "Medical Clinic" example files from the
  buildingSMART alliance / NIBS "common BIM files" (https://www.nibs.org/page/bsa_commonbimfiles).
- How it was identified: the BIMData Research & Development list of open IFC files
  (https://github.com/bimdata/BIMData-Research-and-Development/blob/master/pages/IFC_FILES.md) lists "Medical Clinic"
  with this TIB archive and the NIBS portal as sources.
- Verification performed: the archive contents have the expected Medical Clinic names and sizes (matching the
  sizes listed by BIMData for the NBU_MedicalClinic_* files), and the IFC headers show Autodesk Revit (MEP) 2011/2013
  exports of the same project. The NIBS portal link itself did not respond to a HEAD request, so the original
  publisher copy was **not** byte-compared.
- **Licence:** no licence text is included in the archive and none was verified. Treated as publicly released
  research/sample data from buildingSMart alliance/NIBS; check the original publisher's terms before redistribution.
  Do not commit the files.

## Files (all IFC2X3, `ViewDefinition [CoordinationView]`)

| filename | discipline | bytes | exporter / header |
|---|---|---|---|
| NBU_MedicalClinic_Eng-MEP.ifc | MEP (mechanical + plumbing + other) - **primary MEP model** | 207,337,174 | Autodesk Revit MEP 2011, 2011-09-06 |
| NBU_MedicalClinic_Eng-MEP-Optimized.ifc | MEP, Solibri-optimised variant | 125,780,663 | same, Solibri IFC Optimizer |
| NBU_MedicalClinic_Eng-HVAC.ifc | HVAC | 27,370,562 | Autodesk Revit MEP 2013, 2012-03-29 (source `Clinic_M 11-30-2011revG.ifc`) |
| NBU_MedicalClinic_Eng-ELE.ifc | Electrical | 11,967,601 | Autodesk Revit 2013, 2012-12-18 |
| NBU_MedicalClinic_Arch.ifc | Architecture (walls, slabs, spaces) - **host model** | 18,141,412 | Autodesk Revit Architecture 2011, 2011-09-06 |
| NBU_MedicalClinic_Arch-Optimized.ifc | Architecture, optimised | 13,208,096 | Solibri IFC Optimizer |
| NBU_MedicalClinic_Eng-CON.ifc | Structure (beams, columns, footings, slabs) - **host model** | 19,375,987 | Autodesk Revit Architecture 2011, 2011-07-11 |
| NBU_MedicalClinic_Eng-CON-Optimized.ifc | Structure, optimised (byte-identical size to Eng-CON) | 19,375,987 | Solibri IFC Optimizer |

Note the naming differs from the `NBU_MedicalClinic_MEP / _ARC / _STR` names used in the brief: Eng-MEP = MEP,
Arch = ARC, Eng-CON = structural (concrete) model.
