export const PI = 3.14;

export interface Shape {
  area(): number;
}

export function square(x: number): number {
  return x * x;
}

/** A circle of radius r. */
export class Circle implements Shape {
  constructor(private r: number) {}

  area(): number {
    return PI * square(this.r);
  }
}

export default class Square implements Shape {
  constructor(private side: number) {}

  area(): number {
    return square(this.side);
  }

  double(): Square {
    return new Square(this.side * 2).grow();
  }

  grow(): Square {
    return this;
  }
}
