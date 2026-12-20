// Smallest sizes for things the phone draws small, so a shared screen laid out for a 360 dp phone
// still reads from the sofa. The TV variants of the shared tiles raise their size to these floors.
export const TV_MIN = {
  /** Poster card width (2:3). A 1080p Google TV is about 1440 dp wide, so this fits six across between the overscan margins. */
  poster: 180,
  /** Square cover tile width. */
  tile: 180,
  /** 16:9 resume card width. */
  wide: 320,
} as const;

export function atLeast(size: number, floor: number): number {
  return Math.max(size, floor);
}
