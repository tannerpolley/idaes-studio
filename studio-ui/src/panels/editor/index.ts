import type { Panels } from "../../shell/slots";
import General from "./GeneralSheet";
import Connections from "./ConnectionsSheet";
import Streams from "./StreamsSheet";
import Thermal from "./ThermalSheet";
import { CalculationParameters } from "../../canvas/StreamPopover";
import "./editor.css";
export default {
  General,
  Connections,
  "Calculation Parameters": CalculationParameters,
  "Inlet / Outlet Streams": Streams,
  "Thermal & Results": Thermal,
} satisfies Panels;
