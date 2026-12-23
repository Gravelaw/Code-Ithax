import { num } from "../words.ts";
import type { Link } from "./layout.ts";

/** The lines of a drawing as a table (the drawing's own text alternative): the Overview's and the Explorer's
 * Project level's. With `onOpen` each name opens what it names. */
export function DependencyTable(props: { links: Link[]; name: (id: string) => string; onOpen?: (id: string) => void }) {
  const { links, name, onOpen } = props;
  const end = (id: string) =>
    onOpen ? (
      <button type="button" className="cx-link" onClick={() => onOpen(id)}>
        {name(id)}
      </button>
    ) : (
      name(id)
    );
  return (
    <table className="cx-table">
      <caption className="cx-faint">Dependencies, most used first</caption>
      <thead>
        <tr>
          <th>From</th>
          <th>To</th>
          <th>Kinds</th>
          <th className="cx-num">Uses</th>
        </tr>
      </thead>
      <tbody>
        {[...links]
          .sort((x, y) => y.count - x.count)
          .map((l) => (
            <tr key={`${l.src}>${l.dst}`}>
              <td className="cx-mono">{end(l.src)}</td>
              <td className="cx-mono">{end(l.dst)}</td>
              <td>{l.kinds.join(", ")}</td>
              <td className="cx-num">{num(l.count)}</td>
            </tr>
          ))}
      </tbody>
    </table>
  );
}
