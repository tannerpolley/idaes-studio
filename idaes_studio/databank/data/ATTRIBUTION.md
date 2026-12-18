# Compound and binary interaction data

The JSON files record the repository, revision, path, license and SHA-256
digest of each input in their source tables. Property and interaction records
refer to those tables by source ID.

## Pure compounds

[CalebBell/chemicals at e79047588b30cfabc564c79fb26d760c746877d7](https://github.com/CalebBell/chemicals/tree/e79047588b30cfabc564c79fb26d760c746877d7/chemicals)
distributes the following inputs.

- **chemsep** uses ChemSep8.32.xml, copyright Harry Kooijman and Ross Taylor
  (2021), [Artistic License 2.0](https://opensource.org/license/artistic-2-0).
  See H. A. Kooijman and R. Taylor, *The ChemSep Book*, 2nd edition.
  It supplies identity, constants, ideal-gas reference properties, vaporization
  curves and UNIQUAC parameters. When the Poling table lacks a ranged
  polynomial, the ChemSep RPP polynomial is converted from J/(kmol K)
  to Cp/R. A cubic has a zero fourth-order coefficient.
- **poling_cp** and **poling_antoine** use PolingDatabank.tsv and Antoine
  Collection Poling.tsv. See B. E. Poling, J. M. Prausnitz and J. P. O’Connell,
  *The Properties of Gases and Liquids*, 5th edition, McGraw-Hill, 2001.
- **perry_2_153** and **perry_105** use Perry_Table_2-153_DIPPR_100.tsv
  and Perry Parameters 105.tsv. See D. W. Green and R. H. Perry, editors,
  *Perry’s Chemical Engineers’ Handbook*, 8th edition, McGraw-Hill, 2008.
- **yaws** uses Yaws Hf S0 (g).tsv for missing gas reference quantities.
  See C. L. Yaws, *Thermophysical Properties of Chemicals
  and Hydrocarbons*, 2nd edition, Gulf Professional Publishing, 2014.
- **pubchem**, **identifiers** and **inorganic** use chemical identifiers
  pubchem small.tsv, chemical identifiers example user db.tsv and Inorganic
  db.tsv for formulas and aliases, including PubChem identifiers.

The ChEDL TSV files are distributed under the
[MIT license](https://github.com/CalebBell/chemicals/blob/e79047588b30cfabc564c79fb26d760c746877d7/LICENSE.txt)
by Caleb Bell and contributors.

**water_105** uses the water density coefficients and 273.16–333.15 K range
from *Perry’s Chemical Engineers’ Handbook*, 7th edition, page 2-98, as
transcribed in [IDAES/idaes-pse CO2_H2O_Ideal_VLE.py at cb3d4bfabd9047f49e742540fd2312ad81759e62](https://github.com/IDAES/idaes-pse/blob/cb3d4bfabd9047f49e742540fd2312ad81759e62/idaes/models/properties/modular_properties/examples/CO2_H2O_Ideal_VLE.py)
under BSD-3-Clause. The ChEDL Perry 105 table omits water. Water’s Perry 105
liquid-density fit covers 273.16–333.15 K. Packages using this fit with
temperature bounds above 333.15 K emit a validity warning.

## Binary interactions

[CalebBell/thermo at 2bb466e98439c2395a004e7095d07f9b97a5a0f0](https://github.com/CalebBell/thermo/tree/2bb466e98439c2395a004e7095d07f9b97a5a0f0/thermo/Interaction%20Parameters/ChemSep)
distributes ChemSep pr.json (**chemsep_pr**), nrtl.json (**chemsep_nrtl**)
and uniquac.json (**chemsep_uniquac**) under the Artistic License 2.0.
Studio selects matched pairs, orders them by compound ID, excludes invalid
NRTL nonrandomness coefficients and reverses the sign of thermo’s UNIQUAC
temperature coefficients for exp(−b/T). Both tables already use kelvin.
