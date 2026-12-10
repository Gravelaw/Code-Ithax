import Square, { Circle, square as sq } from "./geometry";
import * as geo from "./geometry.js";
import { readFileSync } from "fs";

export function totalArea(shapes: geo.Shape[]): number {
  return shapes.reduce((sum, s) => sum + s.area(), 0);
}

export const main = (): void => {
  const shapes = [new Circle(1), new Square(2)];
  console.log(totalArea(shapes), sq(3), geo.square(4));
  readFileSync("data.txt");
};

main();
