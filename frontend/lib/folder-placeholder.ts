// Admin > Library folders: the example shown in an empty "Add a folder" box.
// Every library kind shows the same two shapes (a drive path and a network path),
// so a tester who has never typed one sees what is expected. Kept apart from the
// React component so node:test can cover it (folder-placeholder.test.ts).

const FOLDER_NAME: Record<string, string> = {
  movies: "Movies",
  tv: "TV",
  music: "Music",
  music_videos: "MusicVideos",
  podcasts: "Podcasts",
};

export function folderPlaceholder(kind: string): string {
  const name = FOLDER_NAME[kind] ?? "Media";
  return `D:\\${name} or \\\\nas\\media\\${name}`;
}
