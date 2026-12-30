import { useMemo, useRef } from "react";
import { Canvas, useFrame } from "@react-three/fiber";
import * as THREE from "three";

const POINTS = [
  new THREE.Vector3(-0.55, 0.02, 0),
  new THREE.Vector3(-0.14, -0.42, 0),
  new THREE.Vector3(0.68, 0.52, 0),
];
const RADIUS = 0.145;

function Tick({ x, y = 0, z = 0, color, delay, scale = 1 }) {
  const ref = useRef();
  const geometry = useMemo(() => {
    const path = new THREE.CurvePath();
    path.add(new THREE.LineCurve3(POINTS[0], POINTS[1]));
    path.add(new THREE.LineCurve3(POINTS[1], POINTS[2]));
    return new THREE.TubeGeometry(path, 72, RADIUS, 24, false);
  }, []);

  useFrame(({ clock, pointer }) => {
    if (!ref.current) return;
    const t = clock.elapsedTime + delay;
    ref.current.position.y = y + Math.sin(t * 1.15) * 0.1;
    ref.current.rotation.y = THREE.MathUtils.lerp(ref.current.rotation.y, pointer.x * 0.45 + 0.08, 0.05);
    ref.current.rotation.x = THREE.MathUtils.lerp(ref.current.rotation.x, -pointer.y * 0.25, 0.05);
    ref.current.rotation.z = Math.sin(t * 0.7) * 0.03;
  });

  return (
    <group ref={ref} position={[x, y, z]} scale={scale}>
      <mesh geometry={geometry}>
        <meshStandardMaterial color={color} roughness={0.45} metalness={0.05} />
      </mesh>
      <mesh position={POINTS[0]}>
        <sphereGeometry args={[RADIUS, 20, 20]} />
        <meshStandardMaterial color={color} roughness={0.45} metalness={0.05} />
      </mesh>
      <mesh position={POINTS[1]}>
        <sphereGeometry args={[RADIUS, 20, 20]} />
        <meshStandardMaterial color={color} roughness={0.45} metalness={0.05} />
      </mesh>
      <mesh position={POINTS[2]}>
        <sphereGeometry args={[RADIUS, 20, 20]} />
        <meshStandardMaterial color={color} roughness={0.45} metalness={0.05} />
      </mesh>
    </group>
  );
}

export default function TickHero() {
  const still = typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  return (
    <div className="tick-canvas-wrap" aria-hidden="true">
      <Canvas
        camera={{ position: [0, 0.05, 3.8], fov: 42 }}
        dpr={[1, 2]}
        gl={{ alpha: true, antialias: true }}
        frameloop={still ? "demand" : "always"}
      >
        <ambientLight intensity={1.35} color="#FFFDF8" />
        <directionalLight position={[2.5, 4, 4]} intensity={1.5} color="#FFFDF8" />
        <directionalLight position={[-3, -2, 2]} intensity={0.45} color="#DCEBE3" />
        <Tick x={-0.95} y={0.08} z={-0.15} color="#1F5C4F" delay={0} scale={0.92} />
        <Tick x={0} y={-0.06} z={0} color="#1F5C4F" delay={0.8} scale={0.98} />
        <Tick x={0.95} y={0.12} z={0.15} color="#B86E00" delay={1.6} scale={1.06} />
      </Canvas>
    </div>
  );
}
