/** A date as written everywhere in the app, for example "4 Jan 2027". */
export const day = (value: string) =>
  new Date(`${value}T00:00:00`).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
