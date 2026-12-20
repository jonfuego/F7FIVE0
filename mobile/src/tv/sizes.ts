// Smallest sizes for things the phone draws small, so a shared screen laid out for a 360 dp phone
// still reads from the sofa. The TV variants of the shared tiles raise their size to these floors.
// The numbers are in ./tvTheme (a 960 x 540 dp canvas).
import { TV_POSTER } from "./tvTheme";

export const TV_MIN = {
  /** Poster card width (2:3). Seven across fit between the overscan margins of a 960 dp window. */
  poster: TV_POSTER.gridMin,
  /** Square cover tile width. */
  tile: TV_POSTER.tile,
  /** 16:9 resume card width. */
  wide: TV_POSTER.wide,
} as const;

export function atLeast(size: number, floor: number): number {
  return Math.max(size, floor);
}
