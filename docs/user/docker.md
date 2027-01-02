# Run with Docker

### Setup

1. Install [Git](https://git-scm.com/download/win) and [clone](https://docs.github.com/en/enterprise/2.13/user/articles/cloning-a-repository) the master branch
2. Install [Docker](https://docs.docker.com/get-docker/)
3. Open a terminal in the cloned project and execute:  `docker build -t md .`
4. Create a configuration file (`config.json`) in a folder where you want to download your Moodle, use [the wiki](configuration.md) for this
5. Open a terminal in this folder and execute: `docker run --rm -it --net=host -v $(pwd):/files:Z md` or if you use bash: `docker run --rm -it -v $(pwd)/files:/files md`

The times of calendar events are those of your Moodle. The log has the time of the container, which is UTC. Add `-e TZ=Europe/Berlin` with your own time zone
after `docker run` to change that. A few Moodles do not tell their time zone, and then the events have the time of the container too.

For a command after each download, for example a history with git, the program has to be in the container, see [a command after the download](history.md).
