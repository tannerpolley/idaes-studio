import type { Panels } from "../shell/slots";
import PalettePanel from "./PalettePanel";
import ProjectFilesPanel from "./ProjectFilesPanel";
import SnapshotsPanel from "./SnapshotsPanel";
import SpecFlipPanel from "./SpecFlipPanel";
import StreamsPanel from "./StreamsPanel";
import EquationInspector from "./EquationInspector";
import VariableInspector from "./VariableInspector";
import DiagnosticsPanel from "./DiagnosticsPanel";
import OptimizationPanel from "./OptimizationPanel";
import SolverChart from "./SolverChart";
import ActivityFeed from "./ActivityFeed";
import ChatDrawer from "./ChatDrawer";
import ConnectAgentModal from "./ConnectAgentModal";
import "./panels.css";

import editorPanels from "./editor";
import workspacePanels from "./workspace";
const core = {
  "Calculation Parameters": SpecFlipPanel,
  "Inlet / Outlet Streams": StreamsPanel,
  Palette: PalettePanel,
  "Project Files": ProjectFilesPanel,
  Snapshots: SnapshotsPanel,
  Specifications: SpecFlipPanel,
  Streams: StreamsPanel,
  Equations: EquationInspector,
  Variables: VariableInspector,
  Diagnostics: DiagnosticsPanel,
  Optimization: OptimizationPanel,
  Solver: SolverChart,
  Activity: ActivityFeed,
  Chat: ChatDrawer,
  "Connect AI": ConnectAgentModal,
} satisfies Panels;
export default {
  ...core,
  ...editorPanels,
  ...workspacePanels,
} satisfies Panels;
