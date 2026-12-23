import { readFileSync } from "fs";
import { join } from "path";

import { activeGenreKey, genreButtonLabel, genreOptions } from "../genreFilter";

const flat = (rel: string): string => readFileSync(join(__dirname, "..", "..", "..", rel), "utf8").replace(/\s+/g, " ");

describe("the Movies Genre button", () => {
  it("lists All, then every genre once, sorted", () => {
    expect(genreOptions(["Drama", "Action", "Drama", "Comedy"])).toEqual([
      { key: "__all__", label: "All" },
      { key: "Action", label: "Action" },
      { key: "Comedy", label: "Comedy" },
      { key: "Drama", label: "Drama" },
    ]);
  });

  it("falls back to All when the saved genre is gone", () => {
    expect(activeGenreKey(["Action"], "Action")).toBe("Action");
    expect(activeGenreKey(["Action"], "Western")).toBe("__all__");
    expect(activeGenreKey([], "__all__")).toBe("__all__");
  });

  it("says Genre, or which genre is picked", () => {
    expect(genreButtonLabel("__all__")).toBe("Genre");
    expect(genreButtonLabel("Action")).toBe("Genre: Action");
  });

  it("the Movies screen uses the one button, not a chip row of genres", () => {
    const movies = flat("app/(tabs)/movies/movies.tsx");
    expect(movies).toContain("<GenreButton");
    expect(movies).not.toContain('label="Genre"');
    expect(movies).not.toContain("genres.map((g) => ({ key: g, label: g }))");
    const button = flat("src/ui/GenreButton.tsx");
    expect(button).toContain("<Modal");
    expect(button).toContain("onRequestClose={() => setOpen(false)}");
  });
});
