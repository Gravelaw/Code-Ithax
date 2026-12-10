import type * as React from 'react';

/** Starts an action. One `primary` per view. */
export interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: 'primary' | 'secondary' | 'ghost';
  size?: 'md' | 'sm';
  /** Shortcut shown after the label, e.g. "R". */
  kbd?: string;
}
export declare function Button(props: ButtonProps): React.ReactElement;

export interface KbdProps { children: React.ReactNode }
export declare function Kbd(props: KbdProps): React.ReactElement;

export interface TextFieldProps extends React.InputHTMLAttributes<HTMLInputElement> {
  label?: string;
  help?: string;
  /** Monospace, for commands, paths and code. */
  mono?: boolean;
  width?: number | string;
}
export declare function TextField(props: TextFieldProps): React.ReactElement;

export interface CheckboxProps extends React.InputHTMLAttributes<HTMLInputElement> { label: string }
export declare function Checkbox(props: CheckboxProps): React.ReactElement;

export interface RadioGroupProps { legend?: string; options: string[]; value?: string; onChange?: (value: string) => void }
export declare function RadioGroup(props: RadioGroupProps): React.ReactElement;

export interface SegmentedItem { label: string; value: string; count?: number | string }
export interface SegmentedControlProps { items: SegmentedItem[]; value?: string; label?: string; onChange?: (value: string) => void }
export declare function SegmentedControl(props: SegmentedControlProps): React.ReactElement;

export interface SearchTriggerProps { placeholder?: string; shortcut?: string; width?: number; onClick?: () => void }
export declare function SearchTrigger(props: SearchTriggerProps): React.ReactElement;

export interface LocationBarProps { crumbs: string[]; onBack?: () => void; onForward?: () => void }
export declare function LocationBar(props: LocationBarProps): React.ReactElement;

export interface NavItemProps { label: string; href?: string; count?: number | string; tone?: 'fail'; active?: boolean; onClick?: React.MouseEventHandler }
export declare function NavItem(props: NavItemProps): React.ReactElement;

export interface TreeItemProps { name: string; kind?: 'dir' | 'file' | 'symbol'; depth?: number; open?: boolean; selected?: boolean; onClick?: React.MouseEventHandler }
export declare function TreeItem(props: TreeItemProps): React.ReactElement;

export type Status = 'pass' | 'fail' | 'warn' | 'info' | 'neutral';
export interface StatusDotProps { status?: Status; /** Defaults to passed, failed, flaky, running, not run. */ label?: string }
export declare function StatusDot(props: StatusDotProps): React.ReactElement;

export interface ProgressBarProps { value: number; label?: string; detail?: string; width?: number }
export declare function ProgressBar(props: ProgressBarProps): React.ReactElement;

export interface BannerProps { tone?: 'fail' | 'warn' | 'info'; action?: string; onAction?: () => void; width?: number; children: React.ReactNode }
export declare function Banner(props: BannerProps): React.ReactElement;

export interface SectionProps { title: string; count?: number | string; open?: boolean; children?: React.ReactNode }
export declare function Section(props: SectionProps): React.ReactElement;

export interface KeyValueProps { rows: [React.ReactNode, React.ReactNode][]; width?: number }
export declare function KeyValue(props: KeyValueProps): React.ReactElement;

export interface Column { key: string; label: string; align?: 'left' | 'right'; mono?: boolean; width?: number }
export interface DataTableProps { columns: Column[]; rows: Record<string, React.ReactNode>[]; /** Index of the selected row. */ selected?: number }
export declare function DataTable(props: DataTableProps): React.ReactElement;

export interface KpiTileProps { label: string; value: string; sub?: string }
export declare function KpiTile(props: KpiTileProps): React.ReactElement;

export interface SymbolCardProps { name: string; meta?: string; /** The call on a callee card, e.g. "line 121 · (invoice, subtotal)". */ call?: string; state?: 'plain' | 'focus' | 'raise' | 'suspect'; status?: Status; role?: string; width?: number }
export declare function SymbolCard(props: SymbolCardProps): React.ReactElement;

export interface CodeLine { code: string; cov?: 'pass' | 'fail' | 'none'; highlight?: boolean }
export interface CodeBlockProps { lines: (CodeLine | string)[]; startLine?: number; label?: string }
export declare function CodeBlock(props: CodeBlockProps): React.ReactElement;

export interface DiffBlockProps { /** [sign, text]; sign is "-", "+" or " ". */ lines: [string, string][]; label?: string }
export declare function DiffBlock(props: DiffBlockProps): React.ReactElement;

export interface NoteCardProps { anchor: string; location?: string; author?: string; when?: string; status?: 'shared' | 'private' | 'needs review' | string; selected?: boolean; href?: string; width?: number; children: React.ReactNode }
export declare function NoteCard(props: NoteCardProps): React.ReactElement;

export interface PaletteItem { label: string; meta?: string; kbd?: string; mono?: boolean }
export interface CommandPaletteProps { query?: string; groups: { title: string; items: PaletteItem[] }[]; /** Flat index of the highlighted item. */ selected?: number }
export declare function CommandPalette(props: CommandPaletteProps): React.ReactElement;

export interface StatusLineProps { trail?: string[]; items?: string[] }
export declare function StatusLine(props: StatusLineProps): React.ReactElement;

/** Graph: positions are in px inside a GraphCanvas. */
export type SymbolKind = 'fn' | 'method' | 'class' | 'const' | 'var' | 'attr' | 'test' | 'lib' | 'file';
export interface SymbolChipProps { name: string; kind?: SymbolKind; state?: 'plain' | 'focus' | 'fail'; status?: Status; meta?: string; title?: string; width?: number; x?: number; y?: number; onClick?: () => void }
export declare function SymbolChip(props: SymbolChipProps): React.ReactElement;

export interface FileBoxProps { label: string; meta?: string; library?: boolean; width?: number; height?: number; x?: number; y?: number; children?: React.ReactNode }
export declare function FileBox(props: FileBoxProps): React.ReactElement;

export interface CountPillProps { x?: number; y?: number; title?: string; children: React.ReactNode }
export declare function CountPill(props: CountPillProps): React.ReactElement;

export type EdgeKind = 'call' | 'read' | 'test' | 'library' | 'inferred';
export interface GraphEdgeProps {
  from: [number, number];
  to: [number, number];
  kind?: EdgeKind;
  /** Draw in the accent colour: every edge of the selected node. */
  selected?: boolean;
  /** Calls between two files; sets width and shows a CountPill. */
  count?: number;
  /** Curve out sideways by this many px, for links inside one box. */
  arc?: number;
  /** Words shown on hover, e.g. "compute_total calls apply_discount at line 121". */
  title?: string;
  markerPrefix?: string;
}
export declare function GraphEdge(props: GraphEdgeProps): React.ReactElement;
export declare function GraphMarkers(props: { prefix?: string }): React.ReactElement;

export interface GraphCanvasProps { width: number; height: number; label?: string; boxes?: React.ReactNode; edges?: GraphEdgeProps[]; children?: React.ReactNode }
export declare function GraphCanvas(props: GraphCanvasProps): React.ReactElement;

export declare function EdgeLegend(props: {}): React.ReactElement;

export interface ZoomControlProps { level?: 'project' | 'file' | 'function'; onChange?: (level: 'project' | 'file' | 'function') => void }
export declare function ZoomControl(props: ZoomControlProps): React.ReactElement;

declare global {
  interface Window {
    Ithax: {
      Button: typeof Button; Kbd: typeof Kbd; TextField: typeof TextField; Checkbox: typeof Checkbox; RadioGroup: typeof RadioGroup;
      SegmentedControl: typeof SegmentedControl; SearchTrigger: typeof SearchTrigger; LocationBar: typeof LocationBar; NavItem: typeof NavItem;
      TreeItem: typeof TreeItem; StatusDot: typeof StatusDot; ProgressBar: typeof ProgressBar; Banner: typeof Banner; Section: typeof Section;
      KeyValue: typeof KeyValue; DataTable: typeof DataTable; KpiTile: typeof KpiTile; SymbolCard: typeof SymbolCard; CodeBlock: typeof CodeBlock;
      DiffBlock: typeof DiffBlock; NoteCard: typeof NoteCard; CommandPalette: typeof CommandPalette; StatusLine: typeof StatusLine;
      GraphCanvas: typeof GraphCanvas; FileBox: typeof FileBox; SymbolChip: typeof SymbolChip; GraphEdge: typeof GraphEdge; GraphMarkers: typeof GraphMarkers;
      CountPill: typeof CountPill; EdgeLegend: typeof EdgeLegend; ZoomControl: typeof ZoomControl;
    };
  }
}
