// A route file that keeps its phone screen and takes a TV screen when the TV build has one.
//
// The phone and the TV share app/ (one route tree), and Metro swaps `.tv.tsx` files by name, which expo-router
// does not allow for a route file itself (a `login.tv.tsx` would become its own route). So each route that
// needs a TV screen imports a module here that is `null` on the phone (src/screens/tv/<Name>.ts) and the TV
// screen in the TV build (src/screens/tv/<Name>.tv.tsx), and exports `tvOr(PhoneScreen, TvScreen)`: the
// phone gets exactly the component it always had.
import type { ComponentType } from "react";

export function tvOr<P extends object>(phone: ComponentType<P>, tv: ComponentType<P> | null): ComponentType<P> {
  return tv ?? phone;
}
