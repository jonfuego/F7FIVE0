import { loginInitialField } from "../loginFocus";

describe("where the remote starts on the sign-in screen", () => {
  it("starts on the username when the server address is already filled in", () => {
    expect(loginInitialField("http://192.168.1.20:3001")).toBe("username");
    expect(loginInitialField("media.example.com")).toBe("username");
  });

  it("starts on the server field when the address is empty or blank", () => {
    expect(loginInitialField("")).toBe("server");
    expect(loginInitialField("   ")).toBe("server");
  });
});
