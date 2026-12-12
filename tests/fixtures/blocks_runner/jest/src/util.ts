export enum Kind {
  A = 1,
}

export const label = (n: number): string => `n=${n}:${Kind.A}`;
