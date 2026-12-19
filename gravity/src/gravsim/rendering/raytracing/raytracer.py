import math
import numpy as np
from numba import njit, prange

INF = 1e30


class Light:
    """
    A light source, positioned in offset space (relative to the sun).

    position     point light: where it sits.
                 directional light: the direction pointing TOWARD the light.
    color        (r, g, b) 0-255
    intensity    brightness multiplier
    directional  True for a very distant light (parallel rays, no falloff)
    follow       index of a body the light sits on (0 = the sun). It moves with
                 that body and that body never shadows it.
    ref          distance at which a point light has dropped to half brightness
    """

    def __init__(self, position=(0.0, 0.0, 0.0), color=(255, 255, 255), intensity=1.0,
                 directional=False, follow=None, ref=10.0):
        self.position = np.array(position, dtype=float)
        self.color = np.array(color, dtype=float) / 255.0
        self.intensity = intensity
        self.directional = directional
        self.follow = follow
        self.ref = ref


@njit(cache=True, fastmath=True)
def _hit(ox, oy, oz, dx, dy, dz, cx, cy, cz, r):
    """Distance along the ray to the sphere, or INF if it misses."""
    ocx = ox - cx
    ocy = oy - cy
    ocz = oz - cz
    b = dx * ocx + dy * ocy + dz * ocz
    cc = ocx * ocx + ocy * ocy + ocz * ocz - r * r
    disc = b * b - cc
    if disc > 0.0:
        t = -b - math.sqrt(disc)
        if t > 1e-4:
            return t
    return INF


@njit(parallel=True, fastmath=True, cache=True)
def _render(img, w, h, focal, O, right, down, fwd,
            centers, radii, albedo, emissive, n,
            lpos, lcol, lint, lref, ldir, lfollow, nl,
            gidx, gcol, gstr, ng,
            ambient, specular, shininess, invGamma, emissiveBoost, glowReach):
    ox = O[0]
    oy = O[1]
    oz = O[2]

    for j in prange(h):
        v = (j - h * 0.5 + 0.5) / focal
        for i in range(w):
            u = (i - w * 0.5 + 0.5) / focal

            # ---- ray direction (normalized)
            dx = fwd[0] + u * right[0] + v * down[0]
            dy = fwd[1] + u * right[1] + v * down[1]
            dz = fwd[2] + u * right[2] + v * down[2]
            inv = 1.0 / math.sqrt(dx * dx + dy * dy + dz * dz)
            dx *= inv
            dy *= inv
            dz *= inv

            # ---- primary ray: nearest sphere
            tmin = INF
            idx = -1
            for s in range(n):
                t = _hit(ox, oy, oz, dx, dy, dz,
                         centers[s, 0], centers[s, 1], centers[s, 2], radii[s])
                if t < tmin:
                    tmin = t
                    idx = s

            cr = 0.0        # premultiplied color
            cg = 0.0
            cb = 0.0
            alpha = 0.0

            if idx >= 0:
                alpha = 1.0
                px = ox + dx * tmin
                py = oy + dy * tmin
                pz = oz + dz * tmin
                rad = radii[idx]
                nx = (px - centers[idx, 0]) / rad
                ny = (py - centers[idx, 1]) / rad
                nz = (pz - centers[idx, 2]) / rad
                ar = albedo[idx, 0]
                ag = albedo[idx, 1]
                ab = albedo[idx, 2]

                if emissive[idx] == 1:
                    # the sun emits, it is not lit
                    cr = ar * emissiveBoost
                    cg = ag * emissiveBoost
                    cb = ab * emissiveBoost
                else:
                    cr = ar * ambient
                    cg = ag * ambient
                    cb = ab * ambient

                    for l in range(nl):
                        lx = lpos[l, 0]
                        ly = lpos[l, 1]
                        lz = lpos[l, 2]
                        f = lfollow[l]
                        if f >= 0:
                            lx = centers[f, 0]
                            ly = centers[f, 1]
                            lz = centers[f, 2]

                        dist = INF
                        atten = 1.0
                        if ldir[l] == 1:
                            ln = math.sqrt(lx * lx + ly * ly + lz * lz)
                            if ln < 1e-9:
                                ln = 1e-9
                            Lx = lx / ln
                            Ly = ly / ln
                            Lz = lz / ln
                        else:
                            tx = lx - px
                            ty = ly - py
                            tz = lz - pz
                            dist = math.sqrt(tx * tx + ty * ty + tz * tz)
                            if dist < 1e-6:
                                dist = 1e-6
                            Lx = tx / dist
                            Ly = ty / dist
                            Lz = tz / dist
                            ratio = dist / lref[l]
                            atten = 1.0 / (1.0 + ratio * ratio)

                        ndl = nx * Lx + ny * Ly + nz * Lz
                        if ndl > 0.0:
                            # shadow ray from the surface toward the light
                            sx = px + nx * 1e-3
                            sy = py + ny * 1e-3
                            sz = pz + nz * 1e-3
                            occ = False
                            for s in range(n):
                                if s != f:
                                    ts = _hit(sx, sy, sz, Lx, Ly, Lz,
                                              centers[s, 0], centers[s, 1], centers[s, 2], radii[s])
                                    if ts < dist:
                                        occ = True
                                        break

                            if not occ:
                                power = atten * lint[l]
                                k = power * ndl
                                cr += ar * lcol[l, 0] * k
                                cg += ag * lcol[l, 1] * k
                                cb += ab * lcol[l, 2] * k

                                # specular (Blinn-Phong): half vector between light and view
                                hx = Lx - dx
                                hy = Ly - dy
                                hz = Lz - dz
                                hn = math.sqrt(hx * hx + hy * hy + hz * hz)
                                if hn < 1e-9:
                                    hn = 1e-9
                                nh = (nx * hx + ny * hy + nz * hz) / hn
                                if nh > 0.0:
                                    ks = specular * power * math.pow(nh, shininess)
                                    cr += lcol[l, 0] * ks
                                    cg += lcol[l, 1] * ks
                                    cb += lcol[l, 2] * ks

            # ---- glow halos, drawn over anything farther than the glow's center
            for g in range(ng):
                si = gidx[g]
                ocx = centers[si, 0] - ox
                ocy = centers[si, 1] - oy
                ocz = centers[si, 2] - oz
                tca = dx * ocx + dy * ocy + dz * ocz
                if tca > 0.0 and tmin > tca:
                    d2 = ocx * ocx + ocy * ocy + ocz * ocz - tca * tca
                    if d2 < 0.0:
                        d2 = 0.0
                    kk = math.sqrt(d2) / (radii[si] * glowReach)
                    q = 1.0 + kk * kk
                    gv = gstr[g] / (q * q)
                    if gv > 1.0:
                        gv = 1.0
                    if gv < 0.0:
                        gv = 0.0
                    cr = cr * (1.0 - gv) + gcol[g, 0] * gv
                    cg = cg * (1.0 - gv) + gcol[g, 1] * gv
                    cb = cb * (1.0 - gv) + gcol[g, 2] * gv
                    alpha = alpha * (1.0 - gv) + gv

            # ---- encode: non-premultiplied, gamma corrected, RGBA8
            a = alpha
            if a < 1e-6:
                a = 1e-6
            r = cr / a
            gch = cg / a
            b = cb / a
            if r > 1.0:
                r = 1.0
            if gch > 1.0:
                gch = 1.0
            if b > 1.0:
                b = 1.0
            if r < 0.0:
                r = 0.0
            if gch < 0.0:
                gch = 0.0
            if b < 0.0:
                b = 0.0
            if alpha > 1.0:
                alpha = 1.0
            img[j, i, 0] = np.uint8(math.pow(r, invGamma) * 255.0)
            img[j, i, 1] = np.uint8(math.pow(gch, invGamma) * 255.0)
            img[j, i, 2] = np.uint8(math.pow(b, invGamma) * 255.0)
            img[j, i, 3] = np.uint8(alpha * 255.0)


class RayTracer:
    def __init__(self, ambient=0.03, specular=0.25, shininess=40.0,
                 gamma=2.2, emissiveBoost=1.4, glowReach=1.5):
        self.ambient = ambient
        self.specular = specular
        self.shininess = shininess
        self.gamma = gamma
        self.emissiveBoost = emissiveBoost
        self.glowReach = glowReach

    @staticmethod
    def _basis(camera):
        """World-space right / down / forward axes of the camera (matches Camera.project)."""
        cr, sr = math.cos(camera.rot), math.sin(camera.rot)
        cp, sp = math.cos(camera.pitch), math.sin(camera.pitch)
        right = np.array([cr, 0.0, -sr])
        down = np.array([-sp * sr, cp, -sp * cr])
        fwd = np.array([cp * sr, sp, cp * cr])
        return right, down, fwd

    def render(self, camera, w, h, focal, centers, radii, albedo, emissive, lights, glows):
        """Same arguments and return value as the other versions: an (h, w, 4) uint8 RGBA image."""
        n, nl, ng = len(radii), len(lights), len(glows)

        O = np.array([camera.x, camera.y, camera.z], dtype=np.float64)
        right, down, fwd = self._basis(camera)

        centers = np.ascontiguousarray(centers, dtype=np.float64)
        radii = np.ascontiguousarray(radii, dtype=np.float64)
        alb = np.ascontiguousarray((np.asarray(albedo, dtype=np.float64) / 255.0) ** self.gamma)
        emis = np.ascontiguousarray(np.asarray(emissive, dtype=np.int32))

        # pack lights (arrays are at least length 1 so Numba always sees a real array)
        m = max(nl, 1)
        lpos = np.zeros((m, 3))
        lcol = np.zeros((m, 3))
        lint = np.zeros(m)
        lref = np.ones(m)
        ldir = np.zeros(m, dtype=np.int32)
        lfollow = np.full(m, -1, dtype=np.int32)
        for k, light in enumerate(lights):
            lpos[k] = light.position
            lcol[k] = light.color
            lint[k] = light.intensity
            lref[k] = light.ref
            ldir[k] = 1 if light.directional else 0
            lfollow[k] = -1 if light.follow is None else light.follow

        mg = max(ng, 1)
        gidx = np.zeros(mg, dtype=np.int32)
        gcol = np.zeros((mg, 3))
        gstr = np.zeros(mg)
        for k, (si, color, strength) in enumerate(glows):
            gidx[k] = si
            gcol[k] = (np.asarray(color, dtype=np.float64) / 255.0) ** self.gamma
            gstr[k] = strength

        img = np.empty((h, w, 4), dtype=np.uint8)
        _render(img, int(w), int(h), float(focal), O, right, down, fwd,
                centers, radii, alb, emis, int(n),
                lpos, lcol, lint, lref, ldir, lfollow, int(nl),
                gidx, gcol, gstr, int(ng),
                float(self.ambient), float(self.specular), float(self.shininess),
                float(1.0 / self.gamma), float(self.emissiveBoost), float(self.glowReach))
        return img
