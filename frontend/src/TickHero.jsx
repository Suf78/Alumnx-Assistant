import { useMemo, useRef } from "react";
import { Canvas, useFrame } from "@react-three/fiber";
import * as THREE from "three";

function Tick({ x, color, delay }) {
  const ref = useRef();
  const geometry = useMemo(() => {
    const path = new THREE.CurvePath();
    const a = new THREE.Vector3(-0.6, 0, 0);
    const b = new THREE.Vector3(-0.15, -0.45, 0);
    const c = new THREE.Vector3(0.75, 0.55, 0);
    path.add(new THREE.LineCurve3(a, b));
    path.add(new THREE.LineCurve3(b, c));
    return new THREE.TubeGeometry(path, 80, 0.13, 20, false);
  }, []);

  useFrame(({ clock, pointer }) => {
    const t = clock.elapsedTime + delay;
    ref.current.position.y = Math.sin(t * 1.2) * 0.12;
    ref.current.rotation.y = THREE.MathUtils.lerp(ref.current.rotation.y, pointer.x * 0.5, 0.05);
    ref.current.rotation.x = THREE.MathUtils.lerp(ref.current.rotation.x, -pointer.y * 0.3, 0.05);
  });

  return (
    <group ref={ref} position={[x, 0, 0]}>
      <mesh geometry={geometry}>
        <meshStandardMaterial color={color} roughness={0.65} />
      </mesh>
    </group>
  );
}

export default function TickHero() {
  const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  return (
    <div style={{ height: "min(60vh, 460px)" }} aria-hidden="true">
      <Canvas camera={{ position: [0, 0, 4], fov: 45 }} dpr={[1, 2]} frameloop={still ? "demand" : "always"}>
        <ambientLight intensity={1.4} />
        <directionalLight position={[2, 3, 4]} intensity={1.6} />
        <Tick x={-0.75} color="#1F5C4F" delay={0} />
        <Tick x={0} color="#1F5C4F" delay={0.6} />
        <Tick x={0.75} color="#B86E00" delay={1.2} />
      </Canvas>
    </div>
  );
}
