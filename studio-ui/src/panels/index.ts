import type { Panels } from "../shell/slots";
import PalettePanel from "./PalettePanel";
import ProjectFilesPanel from "./ProjectFilesPanel";
import SnapshotsPanel from "./SnapshotsPanel";
import SpecFlipPanel from "./SpecFlipPanel";
import StreamsPanel from "./StreamsPanel";
import EquationInspector from "./EquationInspector";
import DiagnosticsPanel from "./DiagnosticsPanel";
import OptimizationPanel from "./OptimizationPanel";
import SolverChart from "./SolverChart";
import ActivityFeed from "./ActivityFeed";
import ChatDrawer from "./ChatDrawer";
import ConnectAgentModal from "./ConnectAgentModal";
import "./panels.css";

export default {
  Palette: PalettePanel,
  "Project Files": ProjectFilesPanel,
  Snapshots: SnapshotsPanel,
  "Specs & Flip": SpecFlipPanel,
  Streams: StreamsPanel,
  "Equations & Duals": EquationInspector,
  Diagnostics: DiagnosticsPanel,
  "Optimize & Pareto": OptimizationPanel,
  Solver: SolverChart,
  Activity: ActivityFeed,
  Chat: ChatDrawer,
  "Connect Agent": ConnectAgentModal,
} satisfies Required<Panels>;
