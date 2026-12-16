import type { CatalogEntry } from "../api/contracts";

const catalog: Record<string, Record<string, string>> = {
  "Streams & Terminals": {
    Feed: "Feed Stream",
    Product: "Product Stream",
    StateJunction: "Stream Junction",
    Translator: "Property Package Translator",
    StreamScaler: "Stream Scaler",
    PipelineNode: "Pipeline Junction",
    BalanceBlock: "Stream Balance",
  },
  "Mixers & Splitters": {
    Mixer: "Stream Mixer",
    Separator: "Flow Splitter",
    Switch: "Flow Switch",
    HelmMixer: "Steam Mixer",
    HelmSplitter: "Steam Flow Splitter",
  },
  "Separators & Flash": {
    Flash: "Flash Drum",
    FeedFlash: "Feed Flash Drum",
    Membrane: "Membrane Separator",
    H2Membrane: "Hydrogen Recovery Membrane",
    Membrane1D: "1D Membrane Separator",
    SimpleFlash: "Simple Flash Drum",
    Crystallizer: "Crystallizer",
    HelmPhaseSeparator: "Steam Phase Separator",
    SLSeparator: "Solid-Liquid Separator",
    Thickener0D: "Slurry Thickener",
  },
  "Heat Exchangers": {
    Heater: "Heater / Cooler",
    HeatExchanger: "Shell-and-Tube Heat Exchanger",
    HeatExchangerNTU: "NTU Heat Exchanger",
    HeatExchanger1D: "1D Counter-Current Heat Exchanger",
    HeatExchangerLumpedCapacitance: "Dynamic Heat Exchanger",
    FWHCondensing0D: "Condensing Feedwater Heater",
    BoilerFireside: "Boiler Fireside",
    WaterwallSection: "Boiler Waterwall Section",
    Superheater: "Steam Superheater",
    BoilerHeatExchanger: "Boiler Heat Exchanger",
    Condenser: "Condenser",
    CrossFlowHeatExchanger1D: "1D Cross-Flow Heat Exchanger",
    FWH0D: "Feedwater Heater",
    FWH0DDynamic: "Dynamic Feedwater Heater",
    HeatExchangerCrossFlow2D_Header: "2D Cross-Flow Heat Exchanger with Header",
    HeatExchangerWith3Streams: "Three-Stream Heat Exchanger",
    Heater1D: "1D Heater",
    HelmNtuCondenser: "NTU Steam Condenser",
    PlateHeatExchanger: "Plate Heat Exchanger",
    Reboiler: "Reboiler",
    ShellAndTube1D: "1D Shell-and-Tube Heat Exchanger",
    SolventCondenser: "Solvent Condenser",
    SolventReboiler: "Solvent Reboiler",
    SteamHeater: "Steam Heater",
  },
  Reactors: {
    StoichiometricReactor: "Stoichiometric Reactor",
    CSTR: "Continuous Stirred-Tank Reactor",
    PFR: "Plug Flow Reactor",
    EquilibriumReactor: "Equilibrium Reactor",
    GibbsReactor: "Gibbs Free Energy Reactor",
    RPlug: "Plug Flow Reactor",
    MBR: "Moving-Bed Reactor",
    FixedBed0D: "Fixed-Bed Reactor",
    FixedBed1D: "1D Fixed-Bed Reactor",
  },
  "Pressure Changers": {
    PressureChanger: "Pressure Changer",
    Compressor: "Gas Compressor",
    Pump: "Liquid Pump",
    Turbine: "Expansion Turbine",
    Valve: "Control Valve",
    IsentropicCompressor: "Isentropic Compressor",
    IsothermalCompressor: "Isothermal Compressor",
    HelmIsentropicCompressor: "Isentropic Steam Compressor",
    HelmIsentropicTurbine: "Isentropic Steam Turbine",
    HelmValve: "Steam Control Valve",
    HelmPump: "Water Pump",
  },
  "Columns & Contactors": {
    TrayColumn: "Distillation Tray Column",
    PackedColumn: "Packed Absorption Column",
    MSContactor: "Multi-Stage Contactor",
    MB: "Moving-Bed Contactor",
    MovingBed: "Moving-Bed Contactor",
    BFB: "Bubbling Fluidized Bed",
    BubblingFluidizedBed: "Bubbling Fluidized Bed",
    GasSolidContactor: "Gas-Solid Contactor",
    MEAColumn: "Monoethanolamine Absorption Column",
    Tray: "Column Tray",
    FixedBedTSA0D: "Fixed-Bed Temperature Swing Adsorber",
  },
  "Power & Specialty Units": {
    HelmTurbineStage: "Steam Turbine Stage",
    HelmTurbineInletStage: "Turbine Inlet Stage",
    HelmTurbineOutletStage: "Turbine Outlet Stage",
    HelmTurbineMultistage: "Multistage Steam Turbine",
    GasTurbine: "Gas Turbine",
    SOFC: "Solid Oxide Fuel Cell",
    DAC: "Direct Air Capture Contactor",
    SoecDesign: "Water Electrolysis Cell",
    CarbonProcessingUnit: "Carbon Processing Unit",
    Downcomer: "Boiler Downcomer",
    Drum: "Steam Drum",
    Drum1D: "1D Steam Drum",
    GasPipeline: "Gas Pipeline",
    Pipe: "Process Pipe",
    PorousConductiveSlab: "Porous Conductive Slab",
    SocChannel: "Solid Oxide Cell Channel",
    SocConductiveSlab: "Solid Oxide Cell Conductive Slab",
    SocContactResistor: "Solid Oxide Cell Contact Resistor",
    SocTriplePhaseBoundary: "Solid Oxide Cell Triple-Phase Boundary",
    SolidOxideCell: "Solid Oxide Cell",
    SolidOxideModuleSimple: "Simplified Solid Oxide Module",
    WaterPipe: "Water Pipe",
    WaterTank: "Water Tank",
  },
  "Property & Reaction Packages": {
    gas: "Peng-Robinson Gas Properties",
    bt_vle: "Benzene-Toluene Cubic Properties",
    hda_rxn: "HDA Reaction Kinetics",
    ActivityCoeffParameterBlock: "Activity Coefficient Properties",
    BTXParameterBlock: "Benzene-Toluene-Xylene Properties",
    FlueGasParameterBlock: "Flue Gas Properties",
    GasPhaseParameterBlock: "Gas Phase Properties",
    SolidPhaseParameterBlock: "Solid Phase Properties",
    GenericParameterBlock: "General Fluid Properties",
    GenericReactionParameterBlock: "General Reaction Kinetics",
    HelmholtzParameterBlock: "Helmholtz Fluid Properties",
    HeteroReactionParameterBlock: "Heterogeneous Reaction Kinetics",
    Iapws95ParameterBlock: "Water and Steam Properties (IAPWS-95)",
    MethaneParameterBlock: "Methane Combustion Properties",
    NaturalGasParameterBlock: "Natural Gas Properties",
    PropertyInterrogatorBlock: "Property Requirements Analyzer",
    ReactionInterrogatorBlock: "Reaction Requirements Analyzer",
    SWCO2ParameterBlock: "Carbon Dioxide Properties",
    SaponificationParameterBlock: "Saponification Properties",
    SaponificationReactionParameterBlock: "Saponification Reaction Kinetics",
  },
};
export const categories = Object.keys(catalog);
const entries = new Map(
  Object.entries(catalog).flatMap(([category, names]) =>
    Object.entries(names).map(
      ([key, name]) => [key, { category, name }] as const,
    ),
  ),
);
const abbreviations: Record<string, string> = {
  FWH: "Feedwater Heater",
  HX: "Heat Exchanger",
  NTU: "NTU",
  MS: "Multi-Stage",
  PSA: "Pressure Swing Adsorption",
  TSA: "Temperature Swing Adsorption",
  DAC: "Direct Air Capture",
  HDA: "HDA",
  H2: "Hydrogen",
  COL: "Column",
  Vap: "Vapor",
  Liq: "Liquid",
};
export function words(value: string) {
  return value
    .replace(/([A-Z]+)([A-Z][a-z])/g, "$1 $2")
    .replace(/([a-z])([A-Z])/g, "$1 $2")
    .replace(/([a-zA-Z])(\d)/g, "$1 $2")
    .replace(/(\dD)(?=[A-Z])/g, "$1 ")
    .split(/[\s_.,:]+/)
    .filter(Boolean)
    .map((w) => {
      if (Object.hasOwn(abbreviations, w)) return abbreviations[w];
      if (/^(CSTR|PFR|SOFC|BFB)$/.test(w)) return entries.get(w)!.name;
      if (/^\d+D$/.test(w)) return w;
      if (/^\d+$/.test(w)) return w.replace(/^0+(?=\d)/, "");
      return w[0].toUpperCase() + w.slice(1).toLowerCase();
    })
    .join(" ");
}
export function catalogName(type: string) {
  const key = type.split(/[:.]/).at(-1)!;
  if (key === "FWHCondensing0D" && type.includes("_dynamic:"))
    return "Dynamic Condensing Feedwater Heater";
  const prefix = type.includes("methane_iron")
    ? "Methane Reduction · "
    : type.includes("oxygen_iron")
      ? "Iron Oxidation · "
      : "";
  return (
    prefix +
    (entries.get(key)?.name ??
      words(
        key
          .replace(/ReactionParameterBlock$/, " Reaction Kinetics")
          .replace(/ParameterBlock$/, " Properties"),
      ))
  );
}
export function groupCatalog(items: CatalogEntry[], query = "") {
  const groups = new Map(categories.map((c) => [c, [] as CatalogEntry[]]));
  for (const item of items) {
    const category =
      item.kind !== "unit"
        ? "Property & Reaction Packages"
        : (entries.get(item.name)?.category ?? "Power & Specialty Units");
    if (
      [category, catalogName(item.type_id), item.name].some((v) =>
        v.toLowerCase().includes(query.trim().toLowerCase()),
      )
    )
      groups.get(category)!.push(item);
  }
  return [...groups].filter(([, items]) => items.length);
}
