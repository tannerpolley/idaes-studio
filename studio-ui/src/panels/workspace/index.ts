import type { Panels } from "../../shell/slots";
import CompoundsView from "./CompoundsView";
import StreamTable from "./StreamTable";
import SummaryReport from "./SummaryReport";
export default {
  "Compounds & Thermodynamics": CompoundsView,
  "Stream Table": StreamTable,
  "Summary Report": SummaryReport,
} satisfies Panels;
