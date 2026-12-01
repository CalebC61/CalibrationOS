import { InView } from "./InView";
import { Magnetic } from "./Magnetic";
import { useReducedMotion } from "./useReducedMotion";

const EASE = [0.16, 1, 0.3, 1];

export function Reveal({ children, className, y = 12, blur = false, delay = 0 }) {
  const reduce = useReducedMotion();
  if (reduce) return <div className={className}>{children}</div>;
  return (
    <InView
      className={className}
      variants={{
        hidden: { opacity: 1, y, filter: blur ? "blur(3px)" : "blur(0px)" },
        visible: { opacity: 1, y: 0, filter: "blur(0px)" },
      }}
      transition={{ duration: blur ? 0.65 : 0.48, delay, ease: EASE }}
      viewOptions={{ once: true, margin: "0px 0px -8% 0px" }}
      once
    >
      {children}
    </InView>
  );
}

export function HomeMagnetic({ children, className }) {
  const reduce = useReducedMotion();
  if (reduce) return <div className={className}>{children}</div>;
  return (
    <div className={className}>
      <Magnetic
        intensity={0.12}
        range={72}
        springOptions={{ stiffness: 170, damping: 18, mass: 0.35 }}
      >
        {children}
      </Magnetic>
    </div>
  );
}
