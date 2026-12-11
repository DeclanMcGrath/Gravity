import math
import numpy as np

class Light:
    def __init__(self, position=(0.0, 0.0, 0.0), color=(255, 255, 255), intensity=1.0, directional=False, follow=None, ref=10.0):
        self.position = np.array(position, dtype=float)
        self.color = np.array(color, dtype=float) / 255.0
        self.intensity = intensity
        self.directional = directional
        self.follow = follow
        self.ref = ref

    

class RayTracer:
    def __init__(self, ambient=0.03, specular=0.25, shininess=40.0,
                 gamma=2.2, emissiveBoost=1.4, glowReach=1.5):
        self.ambient = ambient
        self.specular = specular
        self.shininess = shininess
        self.gamma = gamma
        self.emissiveBoost = emissiveBoost
        self.glowReach = glowReach
        self._gridKey = None

    ##----------helper methods----------##
    @staticmethod
    def _basis(camera):
        cr, sr = math.cos(camera.rot), math.sin(camera.rot)
        cp, sp = math.cos(camera.pitch), math.sin(camera.pitch)
        right = np.array([cr, 0.0, -sr])
        down = np.array([-sp * sr, cp, -sp * cr])
        fwd = np.array([cp * sr, sp, cp * cr])
        return right, down, fwd
    
    def _rayDirections(self, camera, w, h, focal):
        key = (w, h, focal)
        if self._gridKey != key:
            xs = (np.arange(w) - w / 2 + 0.5) / focal
            ys = (np.arange(h) - h / 2 + 0.5) / focal
            u, v = np.meshgrid(xs, ys)
            self._u = u.ravel()
            self._v = v.ravel()
            self._inv = 1.0 / np.sqrt(1.0 + self._u ** 2 + self._v ** 2)
            self._gridKey = key
        right, down, fwd = self._basis(camera)
        D = fwd[None, :] + self._u[:, None] * right[None, :] + self._v[:, None] * down[None, :]
        return D * self._inv[:, None]
    
    @staticmethod
    def _intersect(O, D, c, r):
        oc = O - c
        b = (D * oc).sum(axis=1)
        cc = (oc * oc).sum(axis=-1) - r * r
        disc = b * b - cc
        hit = disc > 0.0
        t = -b - np.sqrt(np.where(hit, disc, 0.0))
        return np.where(hit & (t > 1e-4), t, np.inf)
    
    ##----------render----------##
    def render(self, camera, w, h, focal, centers, radii, albedo, emissive, lights, glows):
        n = len(radii)
        O = np.array([camera.x, camera.y, camera.z], dtype=float)
        D = self._rayDirections(camera, w, h, focal)
        P = D.shape[0]
        alb_all = (np.asarray(albedo, dtype=float) / 255.0) ** self.gamma   # to linear

        # ---- primary rays: nearest sphere per pixel
        tmin = np.full(P, np.inf)
        idx = np.full(P, -1)
        for i in range(n):
            t = self._intersect(O, D, centers[i], radii[i])
            closer = t < tmin
            tmin = np.where(closer, t, tmin)
            idx = np.where(closer, i, idx)

        rgb = np.zeros((P, 3))       # premultiplied color
        alpha = np.zeros(P)

        hit = idx >= 0
        if hit.any():
            hi = idx[hit]
            Dh = D[hit]
            hp = O + Dh * tmin[hit][:, None]
            nrm = (hp - centers[hi]) / radii[hi][:, None]
            alb = alb_all[hi]
            emis = emissive[hi]
            view = -Dh

            shade = alb * self.ambient
            spec = np.zeros_like(shade)

            for light in lights:
                lp = centers[light.follow] if light.follow is not None else light.position
                if light.directional:
                    d = lp / max(np.linalg.norm(lp), 1e-9)
                    Ld = np.broadcast_to(d, hp.shape)
                    dist = np.full(len(hp), np.inf)
                    atten = np.ones(len(hp))
                else:
                    toL = lp - hp
                    dist = np.maximum(np.linalg.norm(toL, axis=1), 1e-6)
                    Ld = toL / dist[:, None]
                    atten = 1.0 / (1.0 + (dist / light.ref) ** 2)

                ndl = (nrm * Ld).sum(axis=1)
                cand = np.nonzero((ndl > 0) & ~emis)[0]
                if cand.size == 0:
                    continue

                # shadow rays: from the surface toward the light
                org = hp[cand] + nrm[cand] * 1e-3
                dirs = Ld[cand]
                maxd = dist[cand]
                occluded = np.zeros(cand.size, dtype=bool)
                for j in range(n):
                    if j == light.follow:
                        continue
                    occluded |= self._intersect(org, dirs, centers[j], radii[j]) < maxd

                keep = cand[~occluded]
                if keep.size == 0:
                    continue

                power = atten[keep] * light.intensity
                shade[keep] += alb[keep] * light.color * (power * ndl[keep])[:, None]

                half = Ld[keep] + view[keep]
                half = half / np.maximum(np.linalg.norm(half, axis=1), 1e-9)[:, None]
                sp = np.maximum((nrm[keep] * half).sum(axis=1), 0.0) ** self.shininess
                spec[keep] += light.color * (self.specular * power * sp)[:, None]

            shade = shade + spec
            shade[emis] = alb[emis] * self.emissiveBoost    # the sun is not lit, it emits
            rgb[hit] = shade
            alpha[hit] = 1.0

        # ---- glow halos (drawn over anything that is farther away than the glow's center)
        for si, color, strength in glows:
            gc = (np.asarray(color, dtype=float) / 255.0) ** self.gamma
            oc = centers[si] - O
            tca = D @ oc
            d2 = oc @ oc - tca * tca
            valid = (tca > 0) & (tmin > tca)
            d = np.sqrt(np.maximum(d2, 0.0))
            g = strength / (1.0 + (d / (radii[si] * self.glowReach)) ** 2) ** 2
            g = np.where(valid, np.clip(g, 0.0, 1.0), 0.0)
            rgb = rgb * (1.0 - g[:, None]) + gc * g[:, None]
            alpha = alpha * (1.0 - g) + g

        # ---- encode to RGBA8 (non-premultiplied, gamma corrected)
        a = np.maximum(alpha, 1e-6)
        out = np.clip(rgb / a[:, None], 0.0, 1.0) ** (1.0 / self.gamma)
        img = np.empty((P, 4), dtype=np.uint8)
        img[:, :3] = (out * 255.0).astype(np.uint8)
        img[:, 3] = (np.clip(alpha, 0.0, 1.0) * 255.0).astype(np.uint8)
        return np.ascontiguousarray(img.reshape(h, w, 4))
