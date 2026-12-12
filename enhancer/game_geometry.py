"""Transform reference points to physical game-client pixels, independent of Windows DPI."""

REFERENCE = (1920, 1080)


def supported_client(width, height):
    return (type(width) is int and type(height) is int and width > 0 and height > 0
            and width * 9 == height * 16)


def client_point(size, x, y):
    width, height = size
    if not supported_client(width, height) or not (0 <= x < REFERENCE[0] and 0 <= y < REFERENCE[1]):
        raise ValueError('需要完整的 16:9 游戏客户区和有效的界面坐标')
    return int(x * width / REFERENCE[0]), int(y * height / REFERENCE[1])
