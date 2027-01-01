import { Icon } from "./Icon.tsx";
import { Modal } from "./Modal.tsx";

const KEYS: [string[], string][] = [
  [["/"], "Search"],
  [["j", "k"], "Next and previous. The arrow keys work too"],
  [["→", "←"], "Open and close a series, a season or an episode"],
  [["x", "Space"], "Select"],
  [["Shift", "j"], "Select while moving"],
  [["Enter"], "Open the details, and again to move into them"],
  [["d", "Delete"], "Delete what is selected, or else the current row"],
  [["Escape"], "Close, or else clear the selection"],
  [["?"], "This list"],
];

export function KeyboardHelp({ onClose }: { onClose: () => void }) {
  return (
    <Modal labelledBy="help-title" className="help-dialog" onClose={onClose}>
      <header className="dialog-head">
        <h2 id="help-title" tabIndex={-1} data-initial-focus>
          Keyboard
        </h2>
        <button type="button" className="icon-button" aria-label="Close" onClick={onClose}>
          <Icon name="close" />
        </button>
      </header>
      <dl className="keys">
        {KEYS.map(([keys, what]) => (
          <div key={what}>
            <dt>
              {keys.map((key) => (
                <kbd key={key}>{key}</kbd>
              ))}
            </dt>
            <dd>{what}</dd>
          </div>
        ))}
      </dl>
    </Modal>
  );
}
