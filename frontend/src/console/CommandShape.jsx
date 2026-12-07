// A shell command as the backend laid it out (app/command_shape.py), and the independent
// explanation (app/console_explain.py). The raw command is never hidden: these only add.

const FLAG_LABELS = {
  network: "network", deletes: "deletes", writes_outside: "writes outside project/vault",
  sudo: "sudo", publishes: "sends or publishes",
};

export function CommandLines({ lines }) {
  return (
    <code className="sh">
      {lines.map((line, i) => (
        <span key={i} className="perm-cmd-line">
          {line.map(([t, s], j) => (t ? <span key={j} className={`sh-${t}`}>{s}</span> : s))}
        </span>
      ))}
    </code>
  );
}

export function Touches({ shape }) {
  const rows = [["paths", shape?.paths], ["hosts", shape?.hosts]].filter(([, v]) => v?.length);
  if (!rows.length) return null;
  return (
    <dl className="perm-call-rows perm-touches">
      {rows.map(([label, values]) => (
        <div key={label} className="perm-call-row">
          <dt>{label}</dt>
          <dd>{values.map((v) => <code key={v}>{v}</code>)}</dd>
        </div>
      ))}
    </dl>
  );
}

export function Explanation({ explain, tool }) {
  if (!explain) return null;
  const what = tool === "Bash" ? "the command" : "the call";
  if (explain === "pending") {
    return <div className="perm-explain pending">Independent explanation: reading {what}…</div>;
  }
  return (
    <div className="perm-explain">
      <div className="perm-explain-head">
        Independent explanation · a separate model saw only {what}, not this chat{explain.cut ? " (cut short)" : ""}
      </div>
      <div className="perm-explain-says">{explain.says}</div>
      {explain.flags?.length > 0 && (
        <div className="perm-flags">
          {explain.flags.map((f) => <span key={f} className="perm-flag">{FLAG_LABELS[f] || f}</span>)}
        </div>
      )}
    </div>
  );
}
