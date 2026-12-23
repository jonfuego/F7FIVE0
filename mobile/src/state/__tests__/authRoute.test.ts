import { authRedirect } from "../authRoute";

describe("authRedirect", () => {
  it("waits while the saved session is being checked", () => {
    expect(authRedirect("loading", [])).toBeNull();
    expect(authRedirect("loading", ["login"])).toBeNull();
  });

  it("sends a signed-out person to the login screen from anywhere else", () => {
    expect(authRedirect("signedOut", [])).toBe("/login");
    expect(authRedirect("signedOut", ["(tabs)"])).toBe("/login");
    expect(authRedirect("signedOut", ["watch", "[id]"])).toBe("/login");
  });

  it("leaves a signed-out person on the login screen", () => {
    expect(authRedirect("signedOut", ["login"])).toBeNull();
  });

  it("moves a signed-in person off the login screen and nowhere else", () => {
    expect(authRedirect("signedIn", ["login"])).toBe("/");
    expect(authRedirect("signedIn", ["(tabs)"])).toBeNull();
    expect(authRedirect("signedIn", [])).toBeNull();
  });
});
