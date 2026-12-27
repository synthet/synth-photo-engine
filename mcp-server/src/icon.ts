/** The icon of this server. It is in the source code, because a copy of the server can miss a separate file. */

/** A PNG of 32 x 32 pixels from the Synth icon family, as base64. */
const PNG =
    "iVBORw0KGgoAAAANSUhEUgAAACAAAAAgCAYAAABzenr0AAADRklEQVR42u2XT2gTWRzHP28mL0kvaVcbaWs0iVsKwq549RJYFRT01otQxOAuZbsioqy0" +
    "hxUEe1iJiB66AUHJRdjD9rYLXSgr9OJVlHWxdE3bpDG1lk4P0nFehtnDkjHT/O2G9LL+Tu+9eZPv7/d939/3TeD/HmL7QigU2iOEvAZiWAjiQKBNjA+O" +
    "Q1YI5xfHKd3d3NzcqJtAT0/4KDi/AQMdKjgvhHZmY+Pt86oEQqHQHk3zv+gguJuE46gjZSY0NxMhr+0COEBECHm1PNEqTmN4F7XnYvk+MkB8J78w8s0l" +
    "EidOATA3O8Pjhz/t5PXPazDQWO0HonGk9Hvm7jh2yB1L6fc8qxOBKgYaxeEvj3Lp+g+sr70lk77Pm/wykWjs46FGYwSDXfRHDpIcu8Le8D6mUpP89eJZ" +
    "6z7Q09Pr1Kt8/FbKrd62bZSyCAa7PPtMcwsp/ei6DoBSFrdvXCe3lK0JbBjvxPYjqBnFQo611aI713W9ChwgGOxywQHW19YoFlaaMtA0AaVKZNL3sEul" +
    "lhVm2zaZ9D2UsprubUkDq4UVVEmh+3xuUtOPH/F07g8AjiWOMzxyESl9Lv1v8ss7uwtqaWDk6+84EDtEJBrzdMDPmQc8+f1Xz96vTp3lXHK0gjmL/NIi" +
    "ucXXNVu0JQ0kTp4mPjjkAQfcyhutSeknPjhE4uTp9jTQ6WiYwNzsDNmF+SoxHUscr9q7fU0pi+zCPHOzM+35QLnFbqczbvs1E6FpbjE+lsQ0t+oClzXQ" +
    "Uhf0Rw7i9wcqztfHueSoR3Qenw0EiETjLLx62b4P+KTkwreX0bTW5SKExvnRy1Xi/U8J9A9E6N3X5zGZWtSa5ha2bbvzveEwfQP7208gt5RlKjWJUhbF" +
    "Qp7UzQnGx5IeYSplMT6WJHVzgmIhj1IWU6nJuvfAjkVYvpSKhRUXeOLWHeKDQwBkF+b58cb3bv/3DexvCl7LiD40Y6Ky6tzi64rx3x42moE7DmYVA93d" +
    "vS+F4PAu+c+fhvHui20fpc70LhrgdA0Guj8TQj4HIh0Gz0HpiGEYhoeBf7/TtbNAvpPgQuhnyuAAureX368GAjIjhG4BYSDUqls2+msGzANpKF0wjPVl" +
    "PkVF/AMMc0GayyWy5gAAAABJRU5ErkJggg==";

/** For serverInfo. Embedded, so a client needs no download. It names no sizes: some versions of Cursor refused a server that did. */
export const SERVER_ICONS = [{ src: `data:image/png;base64,${PNG}`, mimeType: "image/png" }];
