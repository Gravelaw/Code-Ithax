// A fake of the parts of the `vscode` API the extension uses, for tests (aliased in vitest.config.ts).
import { join } from "node:path";

export class Uri {
  static parse(value: string, _strict?: boolean): Uri {
    return new Uri(value.split(":")[0] ?? "", value);
  }
  private constructor(
    readonly scheme: string,
    readonly fsPath: string,
  ) {}
  static file(path: string): Uri {
    return new Uri("file", path);
  }
  static joinPath(base: Uri, ...parts: string[]): Uri {
    return new Uri(base.scheme, join(base.fsPath, ...parts));
  }
}
export class Position {
  constructor(
    readonly line: number,
    readonly character: number,
  ) {}
}
export class Range {
  readonly start: Position;
  constructor(line: number, character: number, endLine: number, endCharacter: number) {
    this.start = new Position(line, character);
    void endLine;
    void endCharacter;
  }
}
export class Location {
  constructor(
    readonly uri: Uri,
    readonly range: Position,
  ) {}
}
export class CodeLens {
  command?: { title: string; command: string; arguments?: unknown[] };
  constructor(readonly range: Range) {}
}
export class MarkdownString {
  constructor(readonly value: string) {}
}
export class Hover {
  constructor(readonly contents: MarkdownString) {}
}
export class EventEmitter<T> {
  static all: EventEmitter<unknown>[] = [];
  fired = 0;
  constructor() {
    EventEmitter.all.push(this as EventEmitter<unknown>);
  }
  readonly event = (_listener: (e: T) => void) => ({ dispose() {} });
  fire(_e?: T): void {
    this.fired++;
  }
  dispose(): void {}
}
export const StatusBarAlignment = { Left: 1, Right: 2 };
export class ThemeColor {
  constructor(readonly id: string) {}
}

/** An open editor: its file, cursor, and the decorations set on it by type name. */
export class FakeEditor {
  readonly marks = new Map<string, unknown[]>();
  constructor(
    readonly document: { uri: Uri; lineAt: (line: number) => { text: string } },
    readonly selection: { active: Position },
  ) {}
  setDecorations(type: { name: string }, ranges: unknown[]): void {
    this.marks.set(type.name, ranges);
  }
}

export type WorkspaceFolder = { uri: Uri; name: string; index: number };

/** What the extension registered and showed, for tests to drive and read. */
export const fake = {
  folders: [] as WorkspaceFolder[],
  settings: {} as Record<string, unknown>,
  userSettings: {} as Record<string, unknown>,
  lensProvider: null as null | Record<string, (...a: unknown[]) => unknown>,
  hoverProvider: null as null | Record<string, (...a: unknown[]) => unknown>,
  commands: new Map<string, () => void>(),
  warnings: [] as string[],
  infos: [] as string[],
  opened: [] as string[],
  editors: [] as FakeEditor[],
  active: undefined as FakeEditor | undefined,
  decorationTypes: 0,
  status: { text: "", tooltip: "" as string | undefined },
  save: null as null | (() => void),
  configChanged: null as null | ((section: string) => void),
  reset(): void {
    this.folders = [];
    this.settings = {};
    this.userSettings = {};
    this.lensProvider = null;
    this.hoverProvider = null;
    this.commands.clear();
    this.warnings = [];
    this.infos = [];
    this.opened = [];
    this.editors = [];
    this.active = undefined;
    this.decorationTypes = 0;
    this.save = null;
    this.configChanged = null;
    EventEmitter.all = [];
  },
};

export const workspace = {
  getWorkspaceFolder(uri: Uri): WorkspaceFolder | undefined {
    return fake.folders.find((f) => uri.fsPath.startsWith(`${f.uri.fsPath}/`));
  },
  getConfiguration(_section: string) {
    return {
      get: <T>(key: string, fallback: T): T => (key in fake.settings ? (fake.settings[key] as T) : fallback),
      inspect: <T>(key: string) => ({ globalValue: fake.userSettings[key] as T | undefined }),
    };
  },
  onDidChangeConfiguration: (listener: (e: { affectsConfiguration: (section: string) => boolean }) => void) => {
    fake.configChanged = (section: string) => listener({ affectsConfiguration: (s) => section.startsWith(s) });
    return { dispose() {} };
  },
  onDidSaveTextDocument: (listener: () => void) => {
    fake.save = listener;
    return { dispose() {} };
  },
};
export const env = {
  openExternal: async (uri: Uri) => {
    fake.opened.push(uri.fsPath);
    return true;
  },
};
export const window = {
  get visibleTextEditors() {
    return fake.editors;
  },
  get activeTextEditor() {
    return fake.active;
  },
  onDidChangeActiveTextEditor: (_listener: unknown) => ({ dispose() {} }),
  createTextEditorDecorationType: (_options: unknown) => ({
    name: ["failing", "passing", "notRun", "notes", "unreached"][fake.decorationTypes++] ?? "other",
    dispose() {},
  }),
  showInformationMessage: async (message: string) => {
    fake.infos.push(message);
  },
  createStatusBarItem: () => Object.assign(fake.status, { show() {}, dispose() {}, command: "" }),
  showWarningMessage: async (message: string) => {
    fake.warnings.push(message);
  },
};
export const languages = {
  registerCodeLensProvider: (_selector: unknown, provider: Record<string, (...a: unknown[]) => unknown>) => {
    fake.lensProvider = provider;
    return { dispose() {} };
  },
  registerHoverProvider: (_selector: unknown, provider: Record<string, (...a: unknown[]) => unknown>) => {
    fake.hoverProvider = provider;
    return { dispose() {} };
  },
};
export const commands = {
  registerCommand: (name: string, run: () => void) => {
    fake.commands.set(name, run);
    return { dispose() {} };
  },
};
