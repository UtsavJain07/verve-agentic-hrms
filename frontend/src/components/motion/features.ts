import { domAnimation } from "motion/react";

/*
 * Motion's animation engine (animate, variants, exit, hover and in-view
 * gestures). It lives in its own module so the provider can load it after the
 * page is interactive instead of shipping it in the first JavaScript bundle.
 */
export default domAnimation;
