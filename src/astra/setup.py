import os
from glob import glob
from setuptools import setup

package_name = 'astra'


def web_files():
    """Collect web assets preserving subdirectories."""
    data = []
    for root, _, files in os.walk('web'):
        if files:
            dest = os.path.join('share', package_name, root)
            data.append((dest, [os.path.join(root, f) for f in files]))
    return data


setup(
    name=package_name,
    version='1.0.0',
    packages=[package_name],
    data_files=[
        ('share/ament_index/resource_index/packages', ['resource/' + package_name]),
        ('share/' + package_name, ['package.xml']),
        (os.path.join('share', package_name, 'launch'), glob('launch/*.launch.py')),
    ] + web_files(),
    install_requires=['setuptools'],
    zip_safe=True,
    maintainer='Sushanth Sujeer Kumar',
    maintainer_email='sushanthsujeerkumar@gmail.com',
    description='Astra university guide robot GUI and brain',
    license='MIT',
    entry_points={
        'console_scripts': [
            'backend = astra.backend:main',
            'battery_sim = astra.battery_sim:main',
        ],
    },
)
