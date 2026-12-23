# 1-Propanol–benzene flash with ePC-SAFT

Two liquid feeds are mixed, heated to 353 K at 1 atm and separated in an
adiabatic flash. The ePC-SAFT Engine calculates all phase and enthalpy
properties. Install it as described in [ePC-SAFT property packages](../../README.md#epc-saft-property-packages).

```sh
idaes-studio init --project flash --template epcsaft_flash
idaes-studio serve --project flash
```

Select **Run**, then **Compounds & Thermodynamics** and **Check against
Engine**. The example is also in the **Examples** tab.

| Result | Studio | Engine alone |
| --- | --- | --- |
| Vapor fraction | 0.473767 | 0.473767 |
| 1-Propanol in the liquid | 0.621788 | 0.621788 |
| 1-Propanol in the vapor | 0.364725 | 0.364725 |
| Heater duty | 22560.59 W | 22560.59 W |

The smoothed phase-equilibrium equations in IDAES solve the equilibrium at
353.00000016 K instead of 353 K. This changes the vapor fraction by 5e-8 and the
duty by 0.001 W.

## Inputs

| | Feed 1 | Feed 2 |
| --- | --- | --- |
| Flow | 0.5 mol/s | 0.5 mol/s |
| Temperature | 310 K | 320 K |
| 1-Propanol mole fraction | 0.7 | 0.3 |

Both feeds enter at 101325 Pa. The parameters are from Gross and Sadowski,
*Ind. Eng. Chem. Res.* 2001, 40, 1244 for benzene and 2002, 41, 5510 for
1-propanol. The second paper also gives kᵢⱼ = 0.02 for this pair. These values
come with the Engine. Ideal-gas heat capacities and enthalpies of formation
come from the Studio databank.
