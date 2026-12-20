// The focus ring on a TV: a scale of 1.05 to 1.08 and a 2 to 3 dp border, laid out at rest (transparent)
// so nothing shifts when focus arrives. The first TV pass used the design system's 4 px ring, which on a
// 960 dp window is as heavy as a 1.5 sp line of text.
import { tvFieldRing, tvRing, TV_RING } from "../ring";
import { TV_RING_STYLE } from "../tvTheme";

jest.mock("react-native", () => ({ Platform: { isTV: true, OS: "android" } }));

describe("tvRing", () => {
  it("focused: scale 1.05 to 1.08, border 2 to 3 dp, drawn in the focus colour", () => {
    const s = tvRing(true);
    const scale = (s.transform as { scale: number }[])[0].scale;
    expect(scale).toBeGreaterThanOrEqual(1.05);
    expect(scale).toBeLessThanOrEqual(1.08);
    expect(s.borderWidth).toBeGreaterThanOrEqual(2);
    expect(s.borderWidth).toBeLessThanOrEqual(3);
    expect(s.borderColor).toBe(TV_RING.color);
  });

  it("at rest the same border is laid out transparent and nothing is scaled, so focus shifts nothing", () => {
    const rest = tvRing(false);
    const on = tvRing(true);
    expect(rest.borderWidth).toBe(on.borderWidth);
    expect(rest.borderColor).toBe("transparent");
    expect((rest.transform as { scale: number }[])[0].scale).toBe(1);
  });

  it("takes its numbers from the theme", () => {
    expect(TV_RING.scale).toBe(TV_RING_STYLE.scale);
    expect(TV_RING.width).toBe(TV_RING_STYLE.width);
  });

  it("the glow stays soft at this size", () => {
    const s = tvRing(true);
    expect(s.shadowRadius).toBeLessThanOrEqual(10);
    expect(s.elevation).toBeLessThanOrEqual(8);
  });

  it("a text field gets the same border with no scale", () => {
    expect(tvFieldRing(true)).toEqual({ borderWidth: TV_RING_STYLE.width, borderColor: TV_RING.color });
    expect(tvFieldRing(false).borderColor).toBe("transparent");
  });
});
