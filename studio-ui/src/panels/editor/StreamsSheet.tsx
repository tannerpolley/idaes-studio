import { useSelection } from "../../canvas/StreamPopover";
import StreamsPanel from "../StreamsPanel";

export default function StreamsSheet() {
  const { energy, arc, unit } = useSelection();
  return energy ? (
    <p className="sp">No material flow in an energy stream.</p>
  ) : (
    <StreamsPanel key={arc?.name ?? unit?.name} terminals />
  );
}
