from setuptools import setup, find_packages

setup(
    name="sythonlab_email_sender",
    version="0.0.1",
    packages=find_packages(),
    install_requires=[
        "jinja2>=3.1",
    ],
    url="https://github.com/sythonlab/SythonLab-Email-Sender",
    author="José Angel Alvarez Abraira",
    author_email="sythonlab@gmail.com",
    description="Sython Lab Email Sender",
    long_description=open("README.md").read(),
    long_description_content_type="text/markdown",
    classifiers=[
        "Development Status :: 3 - Alpha",
        "Intended Audience :: Developers",
        "Programming Language :: Python :: 3",
        "Programming Language :: Python :: 3.7",
        "Programming Language :: Python :: 3.8",
        "Programming Language :: Python :: 3.9",
    ],
)
