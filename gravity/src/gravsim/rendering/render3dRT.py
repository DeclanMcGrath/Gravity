import ctypes
from ctypes import byref, c_void_p
from collections import deque

import numpy as np
from sdl3 import *


from gravsim.physics.sim import Sim
from gravsim.rendering.camera3d import Camera
from gravsim.rendering.raytracing.raytracer import RayTracer, Light

class Canvas:
    PLANET_COLORS = [(90, 160, 255), (120, 220, 130), (240, 120, 120), (200, 160, 255)]
    SUN_COLOR = (255, 240, 200)

    def __init__(self, x, y, tickSpeed, sim, renderScale=0.5):
        self.sizeX = x
        self.sizeY = y
        self.tickSpeed = tickSpeed
        self.stepsPerSecond = 30
        self.sim = sim
        self.offsets = []

        # world-space sizes (the ray tracer works in real 3D units, not pixels)
        self.sunRadius = 2.5
        self.radiusScale = 0.0004          # planet radius = mass^(1/3) * radiusScale

        self.trailLength = 150
        self.trails = {}

        # ray tracing
        self.renderScale = renderScale     # 1.0 = full resolution, 0.5 = quarter the pixels
        self.rt = RayTracer()
        self.texture = None
        self.lights = [Light(follow=0, color=self.SUN_COLOR, intensity=1.8, ref=12.0)]  # the sun
        self.glows = [(0, (255, 150, 50), 0.9)]                                          # sun halo

        self.camera = Camera(0, 0, -30, 0.0, 0.3)
        self.camera.setScreen(x, y, focal=600)
        self.camera.orbit(0, 0, 0)

        if not SDL_Init(SDL_INIT_VIDEO):
            raise RuntimeError(f"SDL_Init Error: {self._err()}")

        self.window = SDL_CreateWindow(b"Gravity Sim", self.sizeX, self.sizeY, 0)
        if not self.window:
            SDL_Quit()
            raise RuntimeError(f"SDL_CreateWindow Error: {self._err()}")

        self.renderer = SDL_CreateRenderer(self.window, None)
        if not self.renderer:
            SDL_DestroyWindow(self.window)
            SDL_Quit()
            raise RuntimeError(f"SDL_CreateRenderer Error: {self._err()}")

        self.makeTexture()

    def _err(self):
        e = SDL_GetError()
        return e.decode("utf-8") if isinstance(e, bytes) else e

    # ----------------------------------------------------------------- lights
    def addLight(self, light):
        """Add an external light source (see raytracer.Light)."""
        self.lights.append(light)

    # ---------------------------------------------------------------- texture
    def makeTexture(self):
        if self.texture:
            SDL_DestroyTexture(self.texture)
        self.rtW = max(1, int(self.sizeX * self.renderScale))
        self.rtH = max(1, int(self.sizeY * self.renderScale))
        self.texture = SDL_CreateTexture(self.renderer, SDL_PIXELFORMAT_RGBA32,
                                         SDL_TEXTUREACCESS_STREAMING, self.rtW, self.rtH)
        if not self.texture:
            raise RuntimeError(f"SDL_CreateTexture Error: {self._err()}")
        SDL_SetTextureBlendMode(self.texture, SDL_BLENDMODE_BLEND)
        SDL_SetTextureScaleMode(self.texture, SDL_SCALEMODE_LINEAR)

    def setRenderScale(self, scale):
        if scale != self.renderScale:
            self.renderScale = scale
            self.makeTexture()

    # -------------------------------------------------------------- main loop
    def run(self):
        self.running = True
        self.event = SDL_Event()
        last = SDL_GetTicks()
        accum = 0.0

        while self.running:
            while SDL_PollEvent(byref(self.event)):
                if self.event.type == SDL_EVENT_QUIT:
                    self.running = False

            now = SDL_GetTicks()
            accum -= (now - last)/1000.0
            last = now
            steps = int(accum * self.stepsPerSecond)
            accum -= steps / self.stepsPerSecond

            self.handleInput()
            for _ in range(min(steps, 5)):
                self.sim.update()
            self.createOffsets()

            self.handleInput()
            self.sim.update()
            self.createOffsets()

            SDL_SetRenderDrawColor(self.renderer, 0, 0, 0, 255)
            SDL_RenderClear(self.renderer)
            self.drawTrails()      # under the ray traced image
            self.drawScene()       # ray traced planets, sun and shadows
            SDL_RenderPresent(self.renderer)
            SDL_Delay(self.tickSpeed)
        self.close()

    def close(self):
        if self.texture:
            SDL_DestroyTexture(self.texture)
        SDL_DestroyRenderer(self.renderer)
        SDL_DestroyWindow(self.window)
        SDL_Quit()

    # ----------------------------------------------------------------- camera
    def handleInput(self):
        keys = SDL_GetKeyboardState(None)
        dRot = dPitch = dDist = 0.0
        if keys[SDL_SCANCODE_LEFT]:
            dRot -= 0.03
        if keys[SDL_SCANCODE_RIGHT]:
            dRot += 0.03
        if keys[SDL_SCANCODE_UP]:
            dPitch -= 0.03
        if keys[SDL_SCANCODE_DOWN]:
            dPitch += 0.03
        if keys[SDL_SCANCODE_W]:
            dDist -= 0.5
        if keys[SDL_SCANCODE_S]:
            dDist += 0.5
        if dRot or dPitch or dDist:
            self.camera.orbit(0, 0, 0, dRot, dPitch, dDist)

        # quality: 1 = fast, 2 = balanced, 3 = sharp
        if keys[SDL_SCANCODE_1]:
            self.setRenderScale(0.33)
        elif keys[SDL_SCANCODE_2]:
            self.setRenderScale(0.5)
        elif keys[SDL_SCANCODE_3]:
            self.setRenderScale(1.0)

    # ---------------------------------------------------------------- offsets
    def createOffsets(self):
        """Each body's position relative to the sun (body 0), plus trail recording."""
        points = self.sim.getPoints()
        sun = points[0].getPosVec().getCartesian()
        self.offsets = []
        for pm in points:
            x, y, z = pm.getPosVec().getCartesian()
            self.offsets.append((x - sun[0], y - sun[1], z - sun[2], pm.getMass()))

        for i, (ox, oy, oz, mass) in enumerate(self.offsets):
            if i == 0:
                continue
            trail = self.trails.setdefault(i, deque(maxlen=self.trailLength))
            trail.append((ox, oy, oz))

    # ------------------------------------------------------------------ scene
    def planetRadius(self, mass):
        return max(0.3, mass ** (1 / 3) * self.radiusScale)

    def drawScene(self):
        n = len(self.offsets)
        centers = np.array([[o[0], o[1], o[2]] for o in self.offsets], dtype=float)
        radii = np.array([self.sunRadius] + [self.planetRadius(o[3]) for o in self.offsets[1:]], dtype=float)
        albedo = np.array([self.SUN_COLOR] +
                          [self.PLANET_COLORS[(i - 1) % len(self.PLANET_COLORS)] for i in range(1, n)],
                          dtype=float)
        emissive = np.array([True] + [False] * (n - 1))

        img = self.rt.render(self.camera, self.rtW, self.rtH, self.camera.focal * self.renderScale,
                             centers, radii, albedo, emissive, self.lights, self.glows)

        SDL_UpdateTexture(self.texture, None, img.ctypes.data_as(c_void_p), self.rtW * 4)
        SDL_RenderTexture(self.renderer, self.texture, None, None)

    def drawTrails(self):
        SDL_SetRenderDrawBlendMode(self.renderer, SDL_BLENDMODE_BLEND)
        for i, trail in self.trails.items():
            r, g, b = self.PLANET_COLORS[(i - 1) % len(self.PLANET_COLORS)]
            count = len(trail)
            prev = None
            for k, (ox, oy, oz) in enumerate(trail):
                p = self.camera.project(ox, oy, oz)
                if p and prev:
                    alpha = int(200 * k / count)
                    SDL_SetRenderDrawColor(self.renderer, r, g, b, alpha)
                    SDL_RenderLine(self.renderer, prev[0], prev[1], p[0], p[1])
                prev = p
        SDL_SetRenderDrawBlendMode(self.renderer, SDL_BLENDMODE_NONE)
