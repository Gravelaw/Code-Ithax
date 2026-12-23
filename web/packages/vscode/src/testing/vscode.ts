// A fake of the parts of the `vscode` API the extension uses, for tests (aliased in vitest.config.ts).
import { join } from "node:path";

export class Uri {
  static parse(value: string, _strict?: boolean): Uri {
    if (value.startsWith("file:")) return Uri.file(value.slice("file:".length));
    return new Uri(value.split(":")[0] ?? "", value);
  }
  toString(): string {
    return this.scheme === "file" ? `file:${this.fsPath}` : this.fsPath;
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
  readonly end: Position;
  constructor(line: number, character: number, endLine: number, endCharacter: number) {
    this.start = new Position(line, character);
    this.end = new Position(endLine, endCharacter);
  }
}
export const CommentMode = { Editing: 0, Preview: 1 };
export const CommentThreadState = { Unresolved: 0, Resolved: 1 };
export const CommentThreadCollapsibleState = { Collapsed: 0, Expanded: 1 };
/** A comment thread the extension made: where, its comments, and what it was set to. */
export class FakeThread {
  canReply = true;
  label?: string;
  contextValue?: string;
  state?: number;
  collapsibleState?: number;
  disposed = false;
  constructor(
    readonly uri: Uri,
    readonly range: Range,
    public comments: { body: MarkdownString | string; mode: number; author: { name: string }; noteId?: string }[],
  ) {}
  dispose(): void {
    this.disposed = true;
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

export class TestMessage {
  constructor(readonly message: string) {}
}
export const TestRunProfileKind = { Run: 1, Debug: 2, Coverage: 3 };

/** A Testing view item: its id, label, file, line and children. */
export class FakeTestItem {
  range?: Range;
  description?: string;
  readonly children = new FakeItems();
  constructor(
    readonly id: string,
    readonly label: string,
    readonly uri?: Uri,
  ) {}
}
export class FakeItems {
  readonly map = new Map<string, FakeTestItem>();
  replace(items: FakeTestItem[]): void {
    this.map.clear();
    for (const i of items) this.map.set(i.id, i);
  }
  add(item: FakeTestItem): void {
    this.map.set(item.id, item);
  }
  forEach(f: (item: FakeTestItem) => void): void {
    for (const i of this.map.values()) f(i);
  }
}
/** What a test run reported, as [outcome, item id, message]. */
export type Reported = [string, string, string?];

export class McpStdioServerDefinition {
  constructor(
    readonly label: string,
    readonly command: string,
    readonly args: string[],
    readonly env: Record<string, string | null>,
  ) {}
  cwd?: Uri;
}

/** A webview panel: its page, what the extension posted to it, and a way to post to the extension. */
export class FakePanel {
  posted: unknown[] = [];
  revealed = 0;
  disposed = false;
  private receive: ((m: unknown) => void) | undefined;
  private onDispose: (() => void) | undefined;
  readonly webview = {
    html: "",
    cspSource: "vscode-webview://panel",
    asWebviewUri: (uri: Uri) => uri,
    postMessage: async (m: unknown) => {
      this.posted.push(m);
      return true;
    },
    onDidReceiveMessage: (listener: (m: unknown) => void) => {
      this.receive = listener;
      return { dispose() {} };
    },
  };
  constructor(
    readonly viewType: string,
    readonly options: Record<string, unknown>,
  ) {}
  /** The webview posts a message to the extension. */
  post(m: unknown): void {
    this.receive?.(m);
  }
  reveal(): void {
    this.revealed++;
  }
  onDidDispose(listener: () => void) {
    this.onDispose = listener;
    return { dispose() {} };
  }
  dispose(): void {
    this.disposed = true;
    this.onDispose?.();
  }
}

export const ViewColumn = { Active: -1, Beside: -2 };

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
  testController: null as null | {
    items: FakeItems;
    resolveHandler?: (item?: FakeTestItem) => Promise<void>;
    refreshHandler?: () => Promise<void>;
    runHandler?: (request: { include?: FakeTestItem[]; exclude?: FakeTestItem[] }, token: unknown) => Promise<void>;
    reported: Reported[];
  },
  notes: null as null | {
    threads: FakeThread[];
    commentingRangeProvider?: { provideCommentingRanges: (document: unknown) => Promise<Range[]> };
  },
  /** The button picked in a modal warning (a confirmation), if any. */
  answer: undefined as string | undefined,
  mcpProvider: null as null | { provideMcpServerDefinitions: () => McpStdioServerDefinition[] },
  status: { text: "", tooltip: "" as string | undefined },
  save: null as null | (() => void),
  close: null as null | ((document: { uri: Uri }) => void),
  clipboard: "",
  configChanged: null as null | ((section: string) => void),
  panels: [] as FakePanel[],
  selected: null as null | (() => void),
  models: [] as FakeModel[],
  /** What the person types in an input box; undefined: they close it. */
  typed: "" as string | undefined,
  /** The progress shown last: its title, and a way to press its Cancel. */
  progress: null as null | { title: string; token: { isCancellationRequested: boolean } },
  /** Each quick pick shown (its items' labels and placeholder) and the index the fake user picks. */
  quickPicks: [] as { labels: string[]; placeHolder?: string }[],
  pickAt: 0 as number | undefined,
  reset(): void {
    this.quickPicks = [];
    this.models = [];
    this.typed = "";
    this.progress = null;
    this.pickAt = 0;
    this.panels = [];
    this.selected = null;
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
    this.testController = null;
    this.mcpProvider = null;
    this.notes = null;
    this.answer = undefined;
    this.save = null;
    this.close = null;
    this.clipboard = "";
    this.configChanged = null;
    EventEmitter.all = [];
  },
};

export const tests = {
  createTestController: (_id: string, _label: string) => {
    const reported: Reported[] = [];
    const c = {
      items: new FakeItems(),
      reported,
      createTestItem: (id: string, label: string, uri?: Uri) => {
        // As VS Code: \0 separates the parts of its own test paths.
        if (id.includes("\0")) throw new Error(`Test IDs may not include the ${JSON.stringify(id)} symbol`);
        return new FakeTestItem(id, label, uri);
      },
      createRunProfile: (_label: string, _kind: number, handler: never) => {
        c.runHandler = handler;
      },
      createTestRun: () => ({
        started: (i: FakeTestItem) => reported.push(["started", i.id]),
        passed: (i: FakeTestItem) => reported.push(["passed", i.id]),
        skipped: (i: FakeTestItem) => reported.push(["skipped", i.id]),
        failed: (i: FakeTestItem, m: TestMessage) => reported.push(["failed", i.id, m.message]),
        errored: (i: FakeTestItem, m: TestMessage) => reported.push(["errored", i.id, m.message]),
        end: () => reported.push(["end", ""]),
      }),
      dispose() {},
    } as NonNullable<typeof fake.testController> & Record<string, unknown>;
    fake.testController = c;
    return c;
  },
};
export const comments = {
  createCommentController: (_id: string, _label: string) => {
    const c = {
      threads: [] as FakeThread[],
      createCommentThread: (uri: Uri, range: Range, list: FakeThread["comments"]) => {
        const t = new FakeThread(uri, range, list);
        c.threads.push(t);
        return t;
      },
      dispose() {},
    };
    fake.notes = c;
    return c;
  },
};
/** A chat model of VS Code's: what it was sent, and what it answers (in parts) or throws. */
export class FakeModel {
  sent: string[] = [];
  maxInputTokens = 1000;
  tokens = 10;
  answer: () => string[] = () => ["an ", "answer"];
  constructor(
    readonly id: string,
    readonly name: string,
    readonly vendor = "copilot",
  ) {}
  async countTokens(): Promise<number> {
    return this.tokens;
  }
  async sendRequest(messages: { text: string }[]) {
    this.sent.push(...messages.map((m) => m.text));
    const parts = this.answer();
    return {
      text: (async function* () {
        yield* parts;
      })(),
    };
  }
}
export class LanguageModelError extends Error {
  constructor(
    message: string,
    readonly code: string,
  ) {
    super(message);
  }
}
export const LanguageModelChatMessage = { User: (text: string) => ({ text }) };
export const ProgressLocation = { Notification: 15 };
export const lm = {
  selectChatModels: async () => fake.models,
  registerMcpServerDefinitionProvider: (_id: string, provider: NonNullable<typeof fake.mcpProvider>) => {
    fake.mcpProvider = provider;
    return { dispose() {} };
  },
};
export const workspace = {
  get workspaceFolders() {
    return fake.folders;
  },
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
  onDidCloseTextDocument: (listener: (document: { uri: Uri }) => void) => {
    fake.close = listener;
    return { dispose() {} };
  },
};
export const env = {
  clipboard: {
    readText: async () => fake.clipboard,
    writeText: async (text: string) => {
      fake.clipboard = text;
    },
  },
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
  onDidChangeTextEditorSelection: (listener: () => void) => {
    fake.selected = listener;
    return { dispose() {} };
  },
  createWebviewPanel: (viewType: string, _title: string, _column: unknown, options: Record<string, unknown>) => {
    const panel = new FakePanel(viewType, options);
    fake.panels.push(panel);
    return panel;
  },
  createTextEditorDecorationType: (_options: unknown) => ({
    name: ["failing", "passing", "notRun", "notes", "unreached"][fake.decorationTypes++] ?? "other",
    dispose() {},
  }),
  showQuickPick: async <T extends { label: string }>(items: T[], options?: { placeHolder?: string }) => {
    fake.quickPicks.push({ labels: items.map((i) => i.label), placeHolder: options?.placeHolder });
    return fake.pickAt === undefined ? undefined : items[fake.pickAt];
  },
  showInputBox: async () => fake.typed,
  withProgress: async <T>(options: { title: string }, work: (progress: unknown, token: unknown) => Promise<T>) => {
    fake.progress = { title: options.title, token: { isCancellationRequested: false } };
    return work({}, fake.progress.token);
  },
  showInformationMessage: async (message: string) => {
    fake.infos.push(message);
  },
  createStatusBarItem: () => Object.assign(fake.status, { show() {}, dispose() {}, command: "" }),
  showWarningMessage: async (message: string, options?: { modal?: boolean }) => {
    fake.warnings.push(message);
    return options?.modal ? fake.answer : undefined;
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
